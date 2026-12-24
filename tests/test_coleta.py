"""Coleta: arquivo que cresce, falha de rede, servidor fora do ar e os blocos do Parsivel²."""
import gzip
import http.server
import threading
from pathlib import Path

import pandas as pd
import pytest

from geracao_netcdf import coleta as C
from geracao_netcdf.aparelhos.parsivel2.telegrama import dividir_por_dia, ler_telegramas

DADOS = Path(__file__).resolve().parent / "dados" / "atto"
PARSIVEL = DADOS / "parsivel_20240120_trecho.txt.gz"
D = pd.Timestamp


class Servidor(http.server.BaseHTTPRequestHandler):
    """Um servidor de verdade, em 127.0.0.1: ETag e 304 como o Apache do LFA, e falhas pedidas."""
    arquivos: dict[str, bytes] = {}
    falhas: list = []            # o que fazer nos próximos pedidos: um código HTTP ou "cortado"
    pedidos: list[tuple[str, int]] = []

    def do_GET(self):
        falha = self.falhas.pop(0) if self.falhas else None
        corpo = self.arquivos.get(self.path)
        etag = f'"{hash(corpo) & 0xffffffff:x}"' if corpo is not None else ""
        codigo = falha if isinstance(falha, int) else 404 if corpo is None else \
            304 if self.headers.get("If-None-Match") == etag else 200
        self.pedidos.append((self.path, codigo))
        self.send_response(codigo)
        if codigo != 200:
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        if falha == "cortado":                    # a conexão cai no meio do arquivo
            self.wfile.write(corpo[: len(corpo) // 2])
            self.wfile.flush()
            self.close_connection = True
            self.connection.close()
            return
        self.wfile.write(corpo)

    def log_message(self, *a):
        pass


@pytest.fixture
def servidor(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(C, "ESPERA_S", 0.0)
    Servidor.arquivos, Servidor.falhas, Servidor.pedidos = {}, [], []
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/"
    s.shutdown()
    s.server_close()


def test_arquivo_que_cresce_e_baixado_de_novo(servidor, tmp_path):
    # a curadoria do dia não tem data no índice: pergunta ao servidor se mudou (HTTP 304)
    Servidor.arquivos["/dia.txt"] = b"ate as 08:00"
    esp = C.Espelho(tmp_path, base=servidor)
    local, novo = esp.baixar(servidor + "dia.txt")
    assert novo and local.read_bytes() == b"ate as 08:00"
    assert esp.baixar(servidor + "dia.txt") == (local, False)
    assert [c for _, c in Servidor.pedidos] == [200, 304]
    Servidor.arquivos["/dia.txt"] = b"o dia inteiro"
    esp = C.Espelho(tmp_path, base=servidor)                 # outra execução, no dia seguinte
    assert esp.baixar(servidor + "dia.txt") == (local, True)
    assert local.read_bytes() == b"o dia inteiro"
    # as duas versões ficam no manifesto; com data no índice, nem pergunta
    assert len(esp.registros()) == 2 and esp.registro(servidor + "dia.txt")["sha256"] == C.sha256(local)
    esp.baixar(servidor + "dia.txt", "2026-12-22 09:33")
    n = len(Servidor.pedidos)
    assert esp.baixar(servidor + "dia.txt", "2026-12-22 09:33") == (local, False)
    assert len(Servidor.pedidos) == n


def test_falha_passageira_tenta_de_novo(servidor, tmp_path):
    Servidor.arquivos["/a.txt"] = b"x" * 5000
    Servidor.falhas = [503, "cortado"]
    esp = C.Espelho(tmp_path, base=servidor)
    local, novo = esp.baixar(servidor + "a.txt")
    assert novo and local.stat().st_size == 5000 and not esp.falhas
    assert not list(tmp_path.glob("*.parcial"))
    # arquivo que não existe não é falha de rede: um pedido só
    n = len(Servidor.pedidos)
    with pytest.raises(C.ArquivoNaoExiste):
        esp.baixar(servidor + "nao_existe.txt")
    assert len(Servidor.pedidos) == n + 1


def test_servidor_fora_do_ar_fica_com_a_copia_local(servidor, tmp_path):
    Servidor.arquivos.update({"/a.txt": b"a", "/b.txt": b"b"})
    esp = C.Espelho(tmp_path, base=servidor)
    esp.baixar(servidor + "a.txt")
    Servidor.falhas = [503] * 50
    (local, novo), (nada, _) = esp.baixar_varios([(servidor + "a.txt", ""), (servidor + "b.txt", "")])
    assert local.read_bytes() == b"a" and not novo and nada is None
    assert sorted(u.rsplit("/", 1)[1] for u, _ in esp.falhas) == ["a.txt", "b.txt"]


# --------------------------------------------------------------------------
# blocos do Parsivel²
# --------------------------------------------------------------------------

def telegramas(inicio: str, n: int) -> bytes:
    """`n` telegramas de 1 em 1 minuto, com o corpo de um telegrama de verdade."""
    modelo = gzip.decompress(PARSIVEL.read_bytes()).decode("latin-1").split("\n01:")[1]
    partes = []
    for t in pd.date_range(inicio, periods=n, freq="min"):
        linhas = [f"20:{t:%H:%M:%S}" if x.startswith("20:") else f"21:{t:%d.%m.%Y}" if x.startswith("21:")
                  else x for x in ("01:" + modelo).split("\n")]
        partes.append("\r\n".join(linhas))
    return ("\r\n".join(partes) + "\r\n").encode("latin-1")


def test_divide_o_bloco_por_dia_sem_mudar_nada(tmp_path):
    bloco = tmp_path / "bloco.gz"
    bruto = telegramas("2026-12-14 23:58:00", 6)
    bloco.write_bytes(gzip.compress(gzip.compress(bruto)))           # duplo, como alguns do FTP
    assert dividir_por_dia(bloco, tmp_path / "dias", {"20261215"}) == {"20261214": 2, "20261215": 4}
    assert [p.name for p in (tmp_path / "dias").iterdir()] == ["parsivel_20261215.txt.gz"]
    recorte = gzip.decompress((tmp_path / "dias" / "parsivel_20261215.txt.gz").read_bytes())
    assert bruto.endswith(recorte) and recorte.startswith(b"01:")
    inteiro, _ = ler_telegramas([bloco])
    um_dia, _ = ler_telegramas([tmp_path / "dias" / "parsivel_20261215.txt.gz"])
    pd.testing.assert_frame_equal(um_dia, inteiro.iloc[2:])


def test_escolhe_os_blocos_pelo_nome_e_pela_data():
    e = [C.Entrada(n, "u/" + n, m, "") for n, m in [
        ("Parsivel2_ATTO_Campina_20231123_20240229.txt.gz", "2024-03-07 15:00"),
        ("Parsivel2_ATTO_Campina_20261112.gz", "2026-12-15 13:23"),
        ("Parsivel2_ATTO_Campina_20261112.7z.gz", "2026-12-16 15:21"),
        ("Parsivel2_ATTO_Campina_20240228.gz.gz", "2026-02-01 09:32"),
        ("Parsivel2_ATTO_Campina_20240228", "2026-02-01 09:32"), ("bkp/", "2022-11-22 13:06")]]
    a, b = C.blocos_parsivel2(e)
    assert a.pode_ter(D("2024-02-29")) and not a.pode_ter(D("2024-03-01"))
    assert b.pode_ter(D("2026-11-12")) and b.pode_ter(D("2026-12-15")) and not b.pode_ter(D("2026-12-16"))


def test_parsivel_da_curadoria_ou_dos_blocos(tmp_path, monkeypatch):
    """Dia 14: curadoria inteira. Dia 15: curadoria pela metade, o bloco tem mais. Dia 16: só
    no bloco seguinte. Dia 17: ninguém tem."""
    servidor = tmp_path / "servidor"
    curadoria = {14: telegramas("2026-12-14 00:00:00", 1440), 15: telegramas("2026-12-15 00:00:00", 10)}
    for dia, corpo in curadoria.items():
        p = servidor / f"Curadoria_Parsivel/2026/12/{dia}/parsivel_202612{dia}.txt"
        p.parent.mkdir(parents=True)
        p.write_bytes(corpo)
    blocos = {"Parsivel2_ATTO_Campina_20261115.gz": telegramas("2026-12-15 00:00:00", 700),
              "Parsivel2_ATTO_Campina_20261215.gz": telegramas("2026-12-15 11:41:00", 800)}
    (servidor / "Parsivel").mkdir()
    for nome, corpo in blocos.items():
        (servidor / "Parsivel" / nome).write_bytes(gzip.compress(corpo))
    base = servidor.as_uri() + "/"

    def listar(url):
        if url.endswith("Parsivel/"):
            return [C.Entrada(n, base + "Parsivel/" + n, "2026-12-16 07:59", "") for n in blocos]
        assert url.endswith("Curadoria_Parsivel/2026/12/")
        return [C.Entrada(f"{d}/", url + f"{d}/", "2026-12-15 08:00", "-") for d in curadoria]
    monkeypatch.setattr(C, "listar", listar)
    esp = C.Espelho(tmp_path / "dados", base=base)
    dias = C.dias_entre("2026-12-14", "2026-12-17")
    b = C.brutos_parsivel2(dias, esp, log=lambda *a: None)
    nomes = {f"{d:%d}": [p.name for p in x.origem] for d, x in b.items()}
    assert nomes == {"14": ["parsivel_20261214.txt", *blocos], "15": list(blocos),
                     "16": ["Parsivel2_ATTO_Campina_20261215.gz"], "17": []}
    # num período longo, os blocos vêm antes: outra ordem de busca, os mesmos arquivos
    c = C.brutos_parsivel2(dias, C.Espelho(tmp_path / "outro", base=base), log=lambda *a: None, blocos_antes=True)
    assert {f"{d:%d}": [p.name for p in x.origem] for d, x in c.items()} == nomes
    tab, resumo = ler_telegramas(b[D("2026-12-15")].leitura)
    assert resumo["registros"] == 1500 and not b[D("2026-12-17")]
    assert tab.index[0] == D("2026-12-14 23:59") and tab.index[-1] == D("2026-12-16 00:59")
    # de novo, inclusive sem rede: a mesma resposta, sem passar pelos blocos outra vez
    monkeypatch.setattr("geracao_netcdf.aparelhos.parsivel2.telegrama.dividir_por_dia",
                        lambda *a: pytest.fail("passou pelo bloco de novo"))
    assert C.brutos_parsivel2(dias, esp, log=lambda *a: None) == b
    monkeypatch.setattr(C, "listar", lambda url: pytest.fail("usou a rede"))
    assert C.brutos_parsivel2(dias, esp, baixar=False) == b
