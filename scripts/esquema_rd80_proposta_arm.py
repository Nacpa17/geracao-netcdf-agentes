"""Gera o esquema do RD-80 com as propostas de docs/decisoes_do_grupo.md (padrão ARM 1.3 e qualidade).

    python scripts/esquema_rd80_proposta_arm.py geracao_netcdf/aparelhos/rd80/netCDF_info.json \\
        geracao_netcdf/aparelhos/rd80/netCDF_info_proposta_arm.json

Parte do esquema atual (o derivado do JSON do grupo) e muda só o que as propostas A1 a A8
pedem, mais os testes de qualidade Q1, Q2 e Q4 (três bits) e a correção do tempo morto (Q3) em duas
variáveis à parte. Os valores das medidas não mudam; mudam atributos, dois tipos, um nome, o formato e os
bits novos do qc.
Para propor só uma parte, apague aqui o bloco do que ficou de fora e gere de novo.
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

# Q1, Q2 e Q4. três coisas que o RD-80 conta sem que caia uma gota, cada uma com o seu bit. Os limites
# vão na seção "constantes": é ela que liga os testes no plug-in
p["constantes"] = {"count_tests": {
    "test_button": {"min_drops": 100, "min_fraction": 0.9, "rain_rate_mm_h": 0.1, "dry_minutes": 5},
    "noise": {"min_fraction": 1.0, "rain_rate_mm_h": 0.1, "dry_minutes": 5},
    "electronic_pattern": {"class_20_min": 25, "ratio_to_18_and_19": 5, "class_20_per_burst": 29.5, "class_6_per_burst": 11}}}
v["qc_number_detected_particles"]["valid_max"] = 127
bits = extras["qc_number_detected_particles"]
bits.update({
    "bit_5_description": "Counts match the processor TEST button: 100 or more drops, at least 90% of them in size "
                         "classes 6 and 7 and half or more in class 7, with no rain rate of 0.1 mm/h or more within 5 minutes.",
    "bit_5_assessment": "Bad",
    "bit_6_description": "Drops only in the smallest size class, with no rain rate of 0.1 mm/h or more within 5 minutes: "
                         "likely wind or acoustic noise.",
    "bit_6_assessment": "Indeterminate",
    "bit_7_description": "Counts match the pattern the processor records when the site power fluctuates (about 29 drops in "
                         "class 20, none in classes 18 and 19, 13 in class 6; once or more in the interval): not rain.",
    "bit_7_assessment": "Bad"})
bits["flag_masks"] = [1, 2, 4, 8, 16, 32, 64]
bits["flag_meanings"] += " test_button noise_in_smallest_class electronic_pattern"
bits["comment"] += (" Bits 5 to 7 flag drops that did not fall; the counts and every variable derived from them are kept as "
                    "recorded. To leave them out, ignore the minutes whose value has a bit assessed as Bad.")
# Q3. as contagens ficam como o aparelho gravou, e o arquivo diz isso; as corrigidas do tempo morto vão ao
# lado, em duas variáveis novas, para comparar
v["num_drop"]["comment"] = ((v["num_drop"].get("comment") or "") + " As recorded, no dead-time correction applied: in heavy rain the "
                            "sensor misses part of the drops, mostly the small ones. See num_drop_dead_time_corrected.").strip()
p["constantes"]["dead_time_correction"] = True
FORMULA = ("Manufacturer's correction (Sheppard and Joe, 1994; Maki et al., 2001): N*(i) = N(i) exp[0.035/T sum_k N(k) ln(Dk / (0.85 "
           "(Di - 0.25)))] over the classes with Dk >= 0.85 Di, T = sample_interval in s, D in mm. Classes without recorded drops stay empty.")
MESMOS = " qc_time qc_sample_interval qc_number_detected_particles"
for nome, base, titulo, comentario in (
        ("num_drop_dead_time_corrected", "num_drop", "Number of raindrops for each class, corrected for the sensor dead time", FORMULA),
        ("rain_rate_dead_time_corrected", "rain_rate", "Rain intensity from the counts corrected for the sensor dead time",
         "Same formula as rain_rate, from num_drop_dead_time_corrected.")):
    nova = {k: x for k, x in v[base].items() if k not in ("Variable ID", "comment")}
    nova.update({"Name": nome, "Shortname": titulo, "Description": titulo, "long_name": titulo,
                 "ancillary_variables": base + MESMOS, "comment": comentario})
    p["variables"][nome] = nova

p["_sobre"] = ("Proposta para o grupo, não é o padrão do pacote: esquema do RD-80 com as "
               "mudanças A1 a A8 e os testes Q1 a Q4 de docs/decisoes_do_grupo.md, gerado "
               "por scripts/esquema_rd80_proposta_arm.py a partir de netCDF_info.json. Uso: "
               "python -m geracao_netcdf.gerar --aparelho rd80 --esquema <este arquivo> ...")
json.dump(p, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=4)
open(dst, "a", encoding="utf-8").write("\n")
print("gravado:", dst)
