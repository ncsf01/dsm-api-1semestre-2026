"""Score municipal do Crédito Fácil.

Metodologia, pesos, dados e fórmulas adaptados do projeto KREDITA
(https://github.com/print-grupo/KREDITA), do grupo print-grupo, usados com a
autorização de Gabriel Herzer. Os dados já calculados ficam em
dados/score_kredita.json; as contas abaixo reproduzem o cálculo para
mostrar a nota de cada indicador em cada município.
"""
import json
import math
import os
from statistics import median

from flask import Blueprint, jsonify, request

PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dados")
EIXOS = ("risco", "capacidade", "inclusao", "demografia")
AJUSTES = {"i01": -1, "i03": -1, "i08": 1, "i11": -1}

bp = Blueprint("kredita", __name__, url_prefix="/api/kredita")

_cache = {}


def limitar(x, inicio, fim):
    return min(fim, max(inicio, x))


def nota(meta, valor):
    tipo, p = meta["kind"], meta["params"]
    if valor is None or tipo == "none":
        return None
    if tipo == "signed":
        return limitar(50 + 50 * valor / p[0], 0, 100)
    if tipo == "informality":
        a, b, c = p
        if valor <= b:
            return limitar(30 + 20 * (valor - a) / (b - a), 30, 50)
        return limitar(50 + 50 * (valor - b) / (c - b), 50, 100)
    x = limitar(valor, p[0], p[-1])
    if tipo == "centerlog":
        a, b, c = p
        if x <= b:
            return 50 * math.log(x / a) / math.log(b / a)
        return 50 + 50 * math.log(x / b) / math.log(c / b)
    a, b = p
    if tipo == "log":
        return limitar(100 * math.log(x / a) / math.log(b / a), 0, 100)
    if tipo == "loginverse":
        return limitar(100 * math.log(b / x) / math.log(b / a), 0, 100)
    if tipo == "linear":
        return 100 * (x - a) / (b - a)
    if tipo == "inverse":
        return 100 * (b - x) / (b - a)
    raise ValueError("Transformação desconhecida: " + tipo)


def calcular(municipio, pacote, meta):
    pesos = pacote["configuracao"]["weights"]
    pesos_m = pacote["pesos_M"]
    cap = pacote["configuracao"]["cap"]
    brutos = municipio["brutos"]
    ativos = [i for i, peso in pesos.items() if peso > 0 or pesos_m.get(i, 0) > 0]
    por_eixo = [[i for i in ativos if meta[i]["eixo"] == eixo and pesos[i] > 0] for eixo in EIXOS]
    originais = {i: nota(meta[i], brutos.get(i)) for i in meta}
    if any(originais[i] is None for i in ativos):
        return None
    indice = sum(originais[i] * peso for i, peso in pesos_m.items())
    phi = limitar(cap * (indice / 50 - 1), -cap, cap) if pacote["configuracao"]["enabled"] else 0
    ajustados = dict(brutos)
    notas = dict(originais)
    for i, sinal in AJUSTES.items():
        ajustados[i] = brutos[i] * (1 + sinal * phi)
        notas[i] = nota(meta[i], ajustados[i])
    eixos = [sum(notas[i] * pesos[i] for i in g) / sum(pesos[i] for i in g) for g in por_eixo]
    return {"score": sum(eixos) / 4, "eixos": eixos, "notas": notas, "ajustados": ajustados,
            "phi": phi, "indiceM": indice}


def carregar():
    if "dados" in _cache:
        return _cache["dados"]
    with open(os.path.join(PASTA, "score_kredita.json"), encoding="utf-8") as arquivo:
        pacote = json.load(arquivo)
    meta = {ind["id"]: ind for ind in pacote["indicadores"]}
    por_codigo = {}
    for m in pacote["municipios"]:
        m["calc"] = calcular(m, pacote, meta) if m["score_disponivel"] else None
        por_codigo[m["cod_municipio"]] = m
    ranqueados = sorted((m for m in pacote["municipios"] if m["calc"]),
                        key=lambda m: (-m["calc"]["score"], m["cod_municipio"]))
    for pos, m in enumerate(ranqueados, 1):
        m["pos"] = pos
    for campo, chave in (("uf", "pos_uf"), ("regiao", "pos_regiao")):
        grupos = {}
        for m in ranqueados:
            grupos.setdefault(m[campo], []).append(m)
        for lista in grupos.values():
            for pos, m in enumerate(lista, 1):
                m[chave] = pos
    _cache["dados"] = (pacote, meta, por_codigo)
    return _cache["dados"]


def arredondar(valor, casas=2):
    return None if valor is None else round(valor, casas)


@bp.get("/metodologia")
def metodologia():
    pacote, _, _ = carregar()
    return jsonify({k: pacote[k] for k in ("base_version", "configuracao", "pesos_finais", "pesos_M",
                                           "indicadores", "observacao")})


@bp.get("/municipios")
def municipios():
    pacote, _, _ = carregar()
    linhas = []
    for m in pacote["municipios"]:
        c = m["calc"]
        linhas.append([m["cod_municipio"], m["municipio"], m["uf"], m["regiao"], m["populacao"],
                       arredondar(c["score"]) if c else None,
                       [arredondar(e, 1) for e in c["eixos"]] if c else None,
                       m.get("pos")])
    resposta = jsonify({"campos": ["cod", "nome", "uf", "regiao", "populacao", "score", "eixos", "pos"],
                        "linhas": linhas})
    resposta.headers["Cache-Control"] = "public, max-age=3600"
    return resposta


@bp.get("/municipio/<cod>")
def municipio(cod):
    _, meta, por_codigo = carregar()
    m = por_codigo.get(cod)
    if not m:
        return jsonify({"erro": "Município não encontrado"}), 404
    c = m["calc"]
    detalhe = {"cod": cod, "nome": m["municipio"], "uf": m["uf"], "regiao": m["regiao"],
               "populacao": m["populacao"], "periodo": m["periodo_referencia"],
               "estimados": m["indicadores_estimados"], "score": None}
    if c:
        detalhe.update({
            "score": arredondar(c["score"]), "eixos": [arredondar(e, 1) for e in c["eixos"]],
            "phi": arredondar(c["phi"], 4), "indiceM": arredondar(c["indiceM"], 1),
            "pos": m["pos"], "pos_uf": m["pos_uf"], "pos_regiao": m["pos_regiao"],
            "indicadores": [{"id": i, "nome": meta[i]["nome"], "eixo": meta[i]["eixo"],
                             "unidade": meta[i]["unidade"], "origem": meta[i]["origin"],
                             "bruto": arredondar(m["brutos"].get(i), 3),
                             "ajustado": arredondar(c["ajustados"].get(i), 3),
                             "nota": arredondar(c["notas"].get(i), 1)} for i in meta]})
    return jsonify(detalhe)


@bp.get("/ufs")
def ufs():
    pacote, _, _ = carregar()
    grupos = {}
    for m in pacote["municipios"]:
        if m["calc"]:
            grupos.setdefault(m["uf"], []).append(m)
    resultado = []
    for uf, lista in sorted(grupos.items()):
        scores = [m["calc"]["score"] for m in lista]
        pop = sum(m["populacao"] or 0 for m in lista)
        ponderado = (sum(m["calc"]["score"] * (m["populacao"] or 0) for m in lista) / pop) if pop else None
        resultado.append({"uf": uf, "regiao": lista[0]["regiao"], "municipios": len(lista),
                          "media": arredondar(sum(scores) / len(scores)),
                          "mediana": arredondar(median(scores)),
                          "ponderada": arredondar(ponderado), "populacao": pop})
    return jsonify(resultado)
