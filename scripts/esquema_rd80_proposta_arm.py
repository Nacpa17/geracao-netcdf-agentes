"""Gera o esquema do RD-80 com as propostas de docs/decisoes_do_grupo.md (padrão ARM 1.3).

    python scripts/esquema_rd80_proposta_arm.py geracao_netcdf/aparelhos/rd80/netCDF_info.json \\
        geracao_netcdf/aparelhos/rd80/netCDF_info_proposta_arm.json

Parte do esquema atual (o derivado do JSON do grupo) e muda só o que as propostas A1 a A8
pedem. Os valores das medidas não mudam; mudam atributos, dois tipos, um nome e o formato.
"""
import copy
import json
import sys

src, dst = sys.argv[1:3]
d = json.load(open(src, encoding="utf-8"))
p = copy.deepcopy(d)
g = p["global attributes"]
v = p["variables"]
extras = p.setdefault("variable_specific_attrs", {})


def global_novo(nome, valor):
    return {"Name": nome, "Datatype": "string", "Optional": False, "value": valor}


# A1. data_level só com o código (5.1.3, 6.7.1); o datastream continua attrd80CA.b1
assert g["data_level"]["value"] == "ARM b1", g["data_level"]["value"]
g["data_level"]["value"] = "b1"
# A2. doi só com o número; a URL vai para doi_url (6.7.1)
url = g["doi"]["value"]
assert url.startswith("https://doi.org/"), url
g["doi"]["value"] = url.removeprefix("https://doi.org/")
# A3. title (6.7.1, recomendado)
TITULO = ("ATTO-Campina Joss-Waldvogel impact disdrometer (RD-80): 1-minute raindrop "
          "size distribution and derived rain parameters")
# A8. Conventions: ARM primeiro, separado por espaço, na versão do padrão usado
assert g["Conventions"]["value"] == "CF-1.8, ARM-1.2", g["Conventions"]["value"]
g["Conventions"]["value"] = "ARM-1.3 CF-1.8"
ordem = {}
for nome, bloco in g.items():          # title no começo e doi_url logo depois do doi
    if nome == "description":
        ordem["title"] = global_novo("title", TITULO)
    ordem[nome] = bloco
    if nome == "doi":
        ordem["doi_url"] = global_novo("doi_url", url)
p["global attributes"] = ordem

# A4. QC (e base_time) em inteiro de 32 bits (6.8.2); permite o modelo clássico
for nome in ("qc_time", "qc_number_detected_particles", "qc_sample_interval",
             "qc_calibration", "base_time"):
    assert v[nome]["Datatype"] == "int64", (nome, v[nome]["Datatype"])
    v[nome]["Datatype"] = "int32"
# A5. QC de várias variáveis (6.8.9): o nome fica, o long_name vira o padrão
v["qc_number_detected_particles"]["long_name"] = "Quality check results"
# A6. indicador de estado sem o prefixo qc_ (6.5, 6.8.2)
novas = {}
for nome, bloco in v.items():
    if nome == "qc_calibration":
        bloco = dict(bloco, Name="calibration_period", plugin_name="qc_calibration")
        nome = "calibration_period"
    novas[nome] = bloco
p["variables"] = novas
if "qc_calibration" in extras:
    extras["calibration_period"] = extras.pop("qc_calibration")
# A7. NETCDF4_CLASSIC: modelo clássico, com compressão (4.0)
p["netcdf_format"] = "NETCDF4_CLASSIC"

p["_sobre"] = ("Proposta para o grupo, não é o padrão do pacote: esquema do RD-80 com as "
               "mudanças A1 a A8 de docs/decisoes_do_grupo.md para o padrão ARM 1.3, gerado "
               "por scripts/esquema_rd80_proposta_arm.py a partir de netCDF_info.json. Uso: "
               "python -m geracao_netcdf.gerar --aparelho rd80 --esquema <este arquivo> ...")
json.dump(p, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=4)
open(dst, "a", encoding="utf-8").write("\n")
print("gravado:", dst)
