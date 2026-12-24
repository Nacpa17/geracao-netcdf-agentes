"""Gera o esquema do RD-80 com as propostas de docs/decisoes_do_grupo.md (padrão ARM 1.3 e qualidade).

    python scripts/esquema_rd80_proposta_arm.py geracao_netcdf/aparelhos/rd80/netCDF_info.json \\
        geracao_netcdf/aparelhos/rd80/netCDF_info_proposta_arm.json

Parte do esquema atual (o derivado do JSON do grupo) e muda só o que as propostas A1 a A8
pedem, mais os testes de qualidade Q1, Q2 e Q4 (três bits), as marcas do que uma pessoa aceitou (Q5, dois
bits) e a correção do tempo morto (Q3) em duas variáveis à parte. Os valores das medidas não mudam; mudam
atributos, dois tipos, um nome, o formato e os bits novos do qc.
Para aplicar só uma parte, depois da decisão do grupo, diga os itens aprovados:

    python scripts/esquema_rd80_proposta_arm.py <de> <para> --itens A1 A2 A3 A4 A7 Q4
"""
import argparse
import copy
import json

ITENS = ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "Q1", "Q2", "Q3", "Q4", "Q5"]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("de")
ap.add_argument("para")
ap.add_argument("--itens", nargs="+", choices=ITENS, default=ITENS, metavar="ITEM", help="os aprovados (padrão: todos)")
a = ap.parse_args()
src, dst, itens = a.de, a.para, set(a.itens)
if "A7" in itens and "A4" not in itens:
    ap.error("o A7 (NETCDF4_CLASSIC) depende do A4: o formato clássico não tem int64")
if itens & {"Q1", "Q2", "Q4", "Q5"} and "A5" not in itens:
    ap.error("os bits Q1, Q2, Q4 e Q5 entram no qc_number_detected_particles como QC de várias variáveis: precisam do A5")
d = json.load(open(src, encoding="utf-8"))
p = copy.deepcopy(d)
g = p["global attributes"]
v = p["variables"]
extras = p.setdefault("variable_specific_attrs", {})


def global_novo(nome, valor):
    return {"Name": nome, "Datatype": "string", "Optional": False, "value": valor}


# A1. data_level só com o código (5.1.3, 6.7.1); o datastream continua attrd80CA.b1
assert g["data_level"]["value"] == "ARM b1", g["data_level"]["value"]
if "A1" in itens:
    g["data_level"]["value"] = "b1"
# A2. doi só com o número; a URL vai para doi_url (6.7.1)
url = g["doi"]["value"]
assert url.startswith("https://doi.org/"), url
if "A2" in itens:
    g["doi"]["value"] = url.removeprefix("https://doi.org/")
# A3. title (6.7.1, recomendado)
TITULO = ("ATTO-Campina Joss-Waldvogel impact disdrometer (RD-80): 1-minute raindrop "
          "size distribution and derived rain parameters")
# A8. Conventions: ARM primeiro, separado por espaço, na versão do padrão usado
assert g["Conventions"]["value"] == "CF-1.8, ARM-1.2", g["Conventions"]["value"]
if "A8" in itens:
    g["Conventions"]["value"] = "ARM-1.3 CF-1.8"
ordem = {}
for nome, bloco in g.items():          # title no começo e doi_url logo depois do doi
    if nome == "description" and "A3" in itens:
        ordem["title"] = global_novo("title", TITULO)
    if nome == "history" and "Q5" in itens:
        ordem["quality_decisions"] = global_novo("quality_decisions", "__AUTO__")
    ordem[nome] = bloco
    if nome == "doi" and "A2" in itens:
        ordem["doi_url"] = global_novo("doi_url", url)
p["global attributes"] = ordem

# A4. QC (e base_time) em inteiro de 32 bits (6.8.2); permite o modelo clássico
for nome in ("qc_time", "qc_number_detected_particles", "qc_sample_interval",
             "qc_calibration", "base_time"):
    assert v[nome]["Datatype"] == "int64", (nome, v[nome]["Datatype"])
    if "A4" in itens:
        v[nome]["Datatype"] = "int32"
# A5. QC de várias variáveis (6.8.9): o nome fica, o long_name vira o padrão
if "A5" in itens:
    v["qc_number_detected_particles"]["long_name"] = "Quality check results"
# A6. indicador de estado sem o prefixo qc_ (6.5, 6.8.2)
novas = {}
for nome, bloco in v.items():
    if nome == "qc_calibration" and "A6" in itens:
        bloco = dict(bloco, Name="calibration_period", plugin_name="qc_calibration")
        nome = "calibration_period"
    novas[nome] = bloco
p["variables"] = novas
if "qc_calibration" in extras and "A6" in itens:
    extras["calibration_period"] = extras.pop("qc_calibration")
# A7. NETCDF4_CLASSIC: modelo clássico, com compressão (4.0)
if "A7" in itens:
    p["netcdf_format"] = "NETCDF4_CLASSIC"

# Q1, Q2 e Q4. três coisas que o RD-80 conta sem que caia uma gota, cada uma com o seu bit. Os limites
# vão na seção "constantes": é ela que liga os testes no plug-in
CONSTANTES = {}
TESTES = {
    "Q1": ("test_button", {"min_drops": 100, "min_fraction": 0.9, "rain_rate_mm_h": 0.1, "dry_minutes": 5}),
    "Q2": ("noise", {"min_fraction": 1.0, "rain_rate_mm_h": 0.1, "dry_minutes": 5}),
    "Q4": ("electronic_pattern", {"class_20_min": 25, "ratio_to_18_and_19": 5, "class_20_per_burst": 29.5, "class_6_per_burst": 11})}
# Q5. o que uma pessoa aceitou, das recomendações do segundo agente (geracao_netcdf/decisoes.py). O bit de
# cada item é fixo, e o que não foi aprovado fica sem uso
BITS = [
    ("Q1", 5, "Bad", "test_button",
     "Counts match the processor TEST button: 100 or more drops, at least 90% of them in size classes 6 and 7 and half or more in "
     "class 7, with no rain rate of 0.1 mm/h or more within 5 minutes."),
    ("Q2", 6, "Indeterminate", "noise_in_smallest_class",
     "Drops only in the smallest size class, with no rain rate of 0.1 mm/h or more within 5 minutes: likely wind or acoustic noise."),
    ("Q4", 7, "Bad", "electronic_pattern",
     "Counts match the pattern the processor records when the site power fluctuates (about 29 drops in class 20, none in classes 18 "
     "and 19, 13 in class 6; once or more in the interval): not rain."),
    ("Q5", 8, "Bad", "flagged_bad_by_a_person",
     "Flagged as bad by a person after the validation of the site instruments, see the global attribute quality_decisions."),
    ("Q5", 9, "Indeterminate", "flagged_suspect_by_a_person",
     "Flagged as suspect by a person after the validation of the site instruments, see the global attribute quality_decisions.")]
aprovados = [x for x in TESTES if x in itens]
usados = [bit for item, bit, *_ in BITS if item in itens]
bits = extras["qc_number_detected_particles"]
if usados:
    if aprovados:
        CONSTANTES["count_tests"] = {TESTES[x][0]: TESTES[x][1] for x in aprovados}
    if "Q5" in itens:
        CONSTANTES["decision_bits"] = {"bad": 8, "suspect": 9, "variables": {"default": ["qc_number_detected_particles"]}}
    v["qc_number_detected_particles"]["valid_max"] = 2**max(usados) - 1
    for item, bit, avaliacao, significado, descricao in BITS:
        if bit > max(usados):
            continue
        bits[f"bit_{bit}_description"] = descricao if bit in usados else "Not used."
        bits[f"bit_{bit}_assessment"] = avaliacao if bit in usados else "Indeterminate"
        bits["flag_masks"] = [*bits["flag_masks"], 2 ** (bit - 1)]
        bits["flag_meanings"] += f" {significado if bit in usados else f'bit_{bit}_not_used'}"
    if aprovados:
        bits["comment"] += " Bits 5 to 7 flag drops that did not fall."
    if "Q5" in itens:
        bits["comment"] += " Bits 8 and 9 carry what a person decided about these minutes."
    bits["comment"] += (" The counts and every variable derived from them are kept as recorded. To leave the flagged minutes out, ignore "
                        "those whose value has a bit assessed as Bad.")
# Q3. as contagens ficam como o aparelho gravou, e o arquivo diz isso; as corrigidas do tempo morto vão ao
# lado, em duas variáveis novas, para comparar
if "Q3" in itens:
    v["num_drop"]["comment"] = ((v["num_drop"].get("comment") or "") + " As recorded, no dead-time correction applied: in heavy rain the "
                                "sensor misses part of the drops, mostly the small ones. See num_drop_dead_time_corrected.").strip()
    CONSTANTES["dead_time_correction"] = True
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
if CONSTANTES:
    p["constantes"] = CONSTANTES

QUAIS = "as mudanças A1 a A8 e os itens Q1 a Q5" if itens == set(ITENS) else "os itens " + ", ".join(x for x in ITENS if x in itens)
p["_sobre"] = (f"Proposta para o grupo, não é o padrão do pacote: esquema do RD-80 com {QUAIS} "
               "de docs/decisoes_do_grupo.md, gerado "
               "por scripts/esquema_rd80_proposta_arm.py a partir de netCDF_info.json. Uso: "
               "python -m geracao_netcdf.gerar --aparelho rd80 --esquema <este arquivo> ...")
json.dump(p, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=4)
open(dst, "a", encoding="utf-8").write("\n")
print("gravado:", dst)
