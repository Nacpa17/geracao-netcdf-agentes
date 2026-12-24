"""Aviso por e-mail (geracao_netcdf/aviso.py), com um servidor SMTP de mentira."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from geracao_netcdf import aviso
from geracao_netcdf.autoconferencia import ALERTA, AVISO, Achado


class SMTPFalso:
    caixa = []

    def __init__(self, servidor, porta, timeout=60, **kw):
        self.servidor, self.porta, self.log = servidor, porta, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.log.append("starttls")

    def login(self, usuario, senha):
        self.log.append(("login", usuario, bool(senha)))

    def send_message(self, msg):
        SMTPFalso.caixa.append((self.servidor, self.porta, self.log, msg))


def config(tmp_path, **extra):
    cfg = {"servidor": "smtp.exemplo", "porta": 587, "usuario": "robo@exemplo",
           "de": "ATTO <robo@exemplo>", "para": "professor@exemplo", **extra}
    p = tmp_path / "email.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def test_config_nao_aceita_senha_no_arquivo(tmp_path):
    with pytest.raises(aviso.ErroDeConfiguracao, match="senha"):
        aviso.carregar_config(config(tmp_path, senha="123"))
    cfg = aviso.carregar_config(config(tmp_path))
    assert cfg["para"] == ["professor@exemplo"] and cfg["senha_env"] == "ATTO_SMTP_SENHA"


def test_manda_so_alertas_novos(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTO_SMTP_SENHA", "senha-de-teste")
    SMTPFalso.caixa.clear()
    cfg = aviso.carregar_config(config(tmp_path))
    achados = [Achado("rd80", ALERTA, "SEM_DADO_NOVO", "último dado há 13 h"),
               Achado("parsivel2", AVISO, "LACUNA", "dado em 80% do dia", "2026-12-02")]
    estado = {}
    agora = datetime(2026, 12, 3, 21, 0, tzinfo=timezone.utc)
    assert aviso.avisar(achados, "Conferência", "# relatório", estado, cfg, agora=agora,
                        smtp=SMTPFalso, log=lambda *a: None) == 1
    servidor, porta, log, msg = SMTPFalso.caixa[-1]
    assert (servidor, porta) == ("smtp.exemplo", 587) and log[0] == "starttls"
    assert log[1] == ("login", "robo@exemplo", True)
    assert msg["To"] == "professor@exemplo" and "1 alerta(s): RD-80" in msg["Subject"]
    assert "último dado há 13 h" in msg.get_body().get_content()
    # o mesmo alerta não volta em menos de 24 h; depois volta
    assert aviso.avisar(achados, "Conferência", "", estado, cfg, agora=agora + timedelta(hours=5),
                        smtp=SMTPFalso, log=lambda *a: None) == 0
    assert aviso.avisar(achados, "Conferência", "", estado, cfg, agora=agora + timedelta(hours=25),
                        smtp=SMTPFalso, log=lambda *a: None) == 1
    assert len(SMTPFalso.caixa) == 2


def test_sem_senha_no_ambiente_nao_manda(tmp_path, monkeypatch):
    monkeypatch.delenv("ATTO_SMTP_SENHA", raising=False)
    cfg = aviso.carregar_config(config(tmp_path))
    with pytest.raises(aviso.ErroDeConfiguracao, match="ATTO_SMTP_SENHA"):
        aviso.testar(cfg, smtp=SMTPFalso)
