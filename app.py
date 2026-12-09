"""Meus Gastos — app local para acompanhar gastos a partir de faturas.

Rode:  python app.py   e abra http://localhost:5050
Os dados ficam só no seu computador, em gastos.db (SQLite).
"""
import hashlib
import os
import re
import sqlite3
import statistics
import webbrowser
from collections import defaultdict
from datetime import date, datetime
from threading import Timer

from flask import Flask, g, jsonify, request, send_from_directory

from categorizer import CATEGORIAS, categorizar, chave_estabelecimento
import json

from parsers import ler_documento

BASE = os.path.dirname(os.path.abspath(__file__))
DADOS_DIR = os.environ.get("DADOS_DIR", BASE)
os.makedirs(DADOS_DIR, exist_ok=True)
DB = os.path.join(DADOS_DIR, "gastos.db")
app = Flask(__name__, static_folder=os.path.join(BASE, "static"))
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024


# ------------------------------------------------------------------ banco
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def fechar(_):
    con = g.pop("db", None)
    if con:
        con.close()


def iniciar_db():
    con = sqlite3.connect(DB)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS importacoes(
        id INTEGER PRIMARY KEY, arquivo TEXT, criado_em TEXT, mes TEXT, qtd INTEGER, total REAL);
    CREATE TABLE IF NOT EXISTS lancamentos(
        id INTEGER PRIMARY KEY, mes TEXT NOT NULL, data TEXT, descricao TEXT, valor REAL,
        categoria TEXT, parcela TEXT, importacao_id INTEGER, hash TEXT UNIQUE);
    CREATE INDEX IF NOT EXISTS ix_lanc_mes ON lancamentos(mes);
    CREATE TABLE IF NOT EXISTS regras(chave TEXT PRIMARY KEY, categoria TEXT);
    CREATE TABLE IF NOT EXISTS orcamentos(categoria TEXT PRIMARY KEY, limite REAL);
    CREATE TABLE IF NOT EXISTS rendas(
        id INTEGER PRIMARY KEY, competencia TEXT, mes_uso TEXT, fonte TEXT, tipo TEXT,
        bruto REAL, descontos REAL, liquido REAL, itens TEXT, arquivo TEXT, criado_em TEXT, hash TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS config(chave TEXT PRIMARY KEY, valor TEXT);
    """)
    con.commit()
    con.close()


def regras_usuario():
    return {r["chave"]: r["categoria"] for r in db().execute("SELECT chave, categoria FROM regras")}


def mes_anterior(mes: str, n=1) -> str:
    a, m = map(int, mes.split("-"))
    m -= n
    while m <= 0:
        m += 12
        a -= 1
    return f"{a:04d}-{m:02d}"


def mes_seguinte(mes: str, n=1) -> str:
    a, m = map(int, mes.split("-"))
    m += n
    while m > 12:
        m -= 12
        a += 1
    return f"{a:04d}-{m:02d}"


# ------------------------------------------------------------------ rotas
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/categorias")
def api_categorias():
    usadas = [r[0] for r in db().execute("SELECT DISTINCT categoria FROM lancamentos")]
    return jsonify(sorted(set(CATEGORIAS) | set(usadas), key=lambda c: (c == "Outros", c)))


@app.get("/api/meses")
def api_meses():
    rows = db().execute("""
        SELECT mes, SUM(total) total, SUM(qtd) qtd FROM (
            SELECT mes, SUM(valor) total, COUNT(*) qtd FROM lancamentos GROUP BY mes
            UNION ALL SELECT mes_uso, 0, 0 FROM rendas GROUP BY mes_uso)
        GROUP BY mes ORDER BY mes DESC""")
    return jsonify([dict(r) for r in rows])


@app.post("/api/importar")
def api_importar():
    mes_form = (request.form.get("mes") or "").strip()  # "auto" ou YYYY-MM
    arquivos = request.files.getlist("arquivos")
    if not arquivos:
        return jsonify({"erro": "Nenhum arquivo enviado."}), 400
    regras = regras_usuario()
    resultados = []
    for f in arquivos:
        nome = f.filename or "arquivo"
        try:
            ref = None
            if re.fullmatch(r"\d{4}-\d{2}", mes_form):
                ref = tuple(map(int, mes_form.split("-")))
            doc = ler_documento(nome, f.read(), ref)
            if doc["tipo"] == "renda":
                resultados.append(salvar_renda(doc["renda"], nome))
                continue
            lancs, ref_detectada = doc["lancs"], doc["ref"]
            ref = ref or ref_detectada
            if not ref:  # tenta achar AAAA-MM no nome do arquivo (ex.: Nubank_2026-11-17.csv)
                m = re.search(r"(20\d{2})[-_.]?(0[1-9]|1[0-2])", nome)
                if m:
                    ref = (int(m.group(1)), int(m.group(2)))
        except Exception as e:  # noqa: BLE001
            resultados.append({"arquivo": nome, "erro": str(e)})
            continue

        cur = db().execute("INSERT INTO importacoes(arquivo, criado_em, mes) VALUES (?,?,?)",
                           (nome, datetime.now().isoformat(timespec="seconds"),
                            f"{ref[0]:04d}-{ref[1]:02d}" if ref else "por data"))
        imp_id = cur.lastrowid
        novos = duplicados = 0
        total = 0.0
        vistos = defaultdict(int)
        for l in lancs:
            mes = f"{ref[0]:04d}-{ref[1]:02d}" if ref else l["data"][:7]
            base = f'{mes}|{l["data"]}|{l["descricao"].strip().lower()}|{l["valor"]:.2f}'
            vistos[base] += 1
            h = hashlib.sha1(f"{base}|{vistos[base]}".encode()).hexdigest()
            try:
                db().execute(
                    "INSERT INTO lancamentos(mes,data,descricao,valor,categoria,parcela,importacao_id,hash)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (mes, l["data"], l["descricao"], l["valor"], categorizar(l["descricao"], regras),
                     l["parcela"], imp_id, h))
                novos += 1
                total += l["valor"]
            except sqlite3.IntegrityError:
                duplicados += 1
        db().execute("UPDATE importacoes SET qtd=?, total=? WHERE id=?", (novos, round(total, 2), imp_id))
        if novos == 0:
            db().execute("DELETE FROM importacoes WHERE id=?", (imp_id,))
        db().commit()
        meses = sorted({(f"{ref[0]:04d}-{ref[1]:02d}" if ref else l["data"][:7]) for l in lancs})
        resultados.append({"arquivo": nome, "novos": novos, "duplicados": duplicados,
                           "total": round(total, 2), "meses": meses})
    return jsonify(resultados)


# ------------------------------------------------------------------ renda
def desloc_renda() -> int:
    r = db().execute("SELECT valor FROM config WHERE chave='desloc_renda'").fetchone()
    return int(r[0]) if r else 1  # padrão: salário de um mês paga as contas do mês seguinte


def salvar_renda(r, arquivo):
    mes_uso = mes_seguinte(r["competencia"], desloc_renda())
    h = hashlib.sha1(f'{r["competencia"]}|{r["fonte"]}|{r["bruto"]:.2f}|{r["liquido"]:.2f}'.encode()).hexdigest()
    try:
        db().execute("INSERT INTO rendas(competencia, mes_uso, fonte, tipo, bruto, descontos, liquido, itens, arquivo,"
                     " criado_em, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (r["competencia"], mes_uso, r["fonte"], "contracheque", r["bruto"], r["descontos"], r["liquido"],
                      json.dumps(r["itens"], ensure_ascii=False), arquivo,
                      datetime.now().isoformat(timespec="seconds"), h))
        db().commit()
        dup = False
    except sqlite3.IntegrityError:
        dup = True
    return {"arquivo": arquivo, "tipo": "renda", "duplicado": dup, "competencia": r["competencia"],
            "mes_uso": mes_uso, "liquido": r["liquido"], "bruto": r["bruto"], "fonte": r["fonte"], "meses": [mes_uso]}


@app.get("/api/rendas")
def api_rendas():
    rows = [dict(r) for r in db().execute("SELECT * FROM rendas ORDER BY competencia DESC, id DESC")]
    for r in rows:
        r["itens"] = json.loads(r["itens"] or "{}")
    return jsonify(rows)


@app.post("/api/rendas")
def api_nova_renda():
    d = request.json or {}
    try:
        liquido = float(str(d.get("liquido")).replace(".", "").replace(",", ".")) if "," in str(d.get("liquido")) \
            else float(d.get("liquido"))
    except (TypeError, ValueError):
        return jsonify({"erro": "Valor inválido"}), 400
    mes = d.get("mes")
    if not mes or not re.fullmatch(r"\d{4}-\d{2}", mes):
        return jsonify({"erro": "Informe o mês"}), 400
    fonte = (d.get("fonte") or "Renda extra").strip()
    h = hashlib.sha1(f"manual|{datetime.now().isoformat()}|{fonte}|{liquido}".encode()).hexdigest()
    db().execute("INSERT INTO rendas(competencia, mes_uso, fonte, tipo, bruto, descontos, liquido, itens, arquivo,"
                 " criado_em, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (mes, mes, fonte, "manual", liquido, 0, liquido, "{}", None,
                  datetime.now().isoformat(timespec="seconds"), h))
    db().commit()
    return jsonify({"ok": True})


@app.patch("/api/rendas/<int:rid>")
def api_editar_renda(rid):
    d = request.json or {}
    if "mes_uso" in d and re.fullmatch(r"\d{4}-\d{2}", d["mes_uso"]):
        db().execute("UPDATE rendas SET mes_uso=? WHERE id=?", (d["mes_uso"], rid))
    for campo in ("liquido", "bruto", "descontos"):
        if campo in d:
            db().execute(f"UPDATE rendas SET {campo}=? WHERE id=?", (float(d[campo]), rid))
    if "fonte" in d:
        db().execute("UPDATE rendas SET fonte=? WHERE id=?", (d["fonte"], rid))
    db().commit()
    return jsonify({"ok": True})


@app.delete("/api/rendas/<int:rid>")
def api_apagar_renda(rid):
    db().execute("DELETE FROM rendas WHERE id=?", (rid,))
    db().commit()
    return jsonify({"ok": True})


@app.get("/api/config")
def api_config():
    return jsonify({"desloc_renda": desloc_renda()})


@app.put("/api/config")
def api_salvar_config():
    d = request.json or {}
    if "desloc_renda" in d:
        n = 1 if int(d["desloc_renda"]) else 0
        db().execute("INSERT OR REPLACE INTO config(chave, valor) VALUES ('desloc_renda', ?)", (str(n),))
        for r in db().execute("SELECT id, competencia FROM rendas WHERE tipo='contracheque'").fetchall():
            db().execute("UPDATE rendas SET mes_uso=? WHERE id=?", (mes_seguinte(r["competencia"], n), r["id"]))
    db().commit()
    return jsonify({"ok": True})


@app.get("/api/importacoes")
def api_importacoes():
    rows = db().execute("SELECT * FROM importacoes ORDER BY id DESC")
    return jsonify([dict(r) for r in rows])


@app.delete("/api/importacoes/<int:imp_id>")
def api_apagar_importacao(imp_id):
    db().execute("DELETE FROM lancamentos WHERE importacao_id=?", (imp_id,))
    db().execute("DELETE FROM importacoes WHERE id=?", (imp_id,))
    db().commit()
    return jsonify({"ok": True})


@app.get("/api/lancamentos")
def api_lancamentos():
    mes = request.args.get("mes")
    rows = db().execute("SELECT * FROM lancamentos WHERE mes=? ORDER BY data, id", (mes,))
    return jsonify([dict(r) for r in rows])


@app.post("/api/lancamentos")
def api_novo_lancamento():
    d = request.json or {}
    try:
        valor = float(str(d.get("valor")).replace(",", "."))
    except ValueError:
        return jsonify({"erro": "Valor inválido"}), 400
    desc = (d.get("descricao") or "").strip() or "(sem descrição)"
    data_l = d.get("data") or date.today().isoformat()
    mes = d.get("mes") or data_l[:7]
    cat = d.get("categoria") or categorizar(desc, regras_usuario())
    h = hashlib.sha1(f"manual|{datetime.now().isoformat()}|{desc}|{valor}".encode()).hexdigest()
    db().execute("INSERT INTO lancamentos(mes,data,descricao,valor,categoria,parcela,importacao_id,hash)"
                 " VALUES (?,?,?,?,?,?,?,?)", (mes, data_l, desc, valor, cat, None, None, h))
    db().commit()
    return jsonify({"ok": True})


@app.patch("/api/lancamentos/<int:lid>")
def api_editar(lid):
    d = request.json or {}
    row = db().execute("SELECT * FROM lancamentos WHERE id=?", (lid,)).fetchone()
    if not row:
        return jsonify({"erro": "não encontrado"}), 404
    afetados = 0
    if "categoria" in d:
        cat = d["categoria"].strip()
        db().execute("UPDATE lancamentos SET categoria=? WHERE id=?", (cat, lid))
        if d.get("aprender", True):
            chave = chave_estabelecimento(row["descricao"])
            if chave:
                db().execute("INSERT OR REPLACE INTO regras(chave, categoria) VALUES (?,?)", (chave, cat))
                # aplica a regra nos outros lançamentos do mesmo estabelecimento
                for r in db().execute("SELECT id, descricao FROM lancamentos WHERE id<>?", (lid,)).fetchall():
                    if chave_estabelecimento(r["descricao"]) == chave:
                        db().execute("UPDATE lancamentos SET categoria=? WHERE id=?", (cat, r["id"]))
                        afetados += 1
    if "descricao" in d:
        db().execute("UPDATE lancamentos SET descricao=? WHERE id=?", (d["descricao"], lid))
    if "valor" in d:
        db().execute("UPDATE lancamentos SET valor=? WHERE id=?", (float(d["valor"]), lid))
    db().commit()
    return jsonify({"ok": True, "outros_atualizados": afetados})


@app.delete("/api/lancamentos/<int:lid>")
def api_apagar(lid):
    db().execute("DELETE FROM lancamentos WHERE id=?", (lid,))
    db().commit()
    return jsonify({"ok": True})


@app.get("/api/orcamentos")
def api_orcamentos():
    return jsonify({r["categoria"]: r["limite"] for r in db().execute("SELECT * FROM orcamentos")})


@app.put("/api/orcamentos")
def api_salvar_orcamentos():
    d = request.json or {}
    db().execute("DELETE FROM orcamentos")
    for cat, lim in d.items():
        try:
            lim = float(str(lim).replace(",", "."))
        except ValueError:
            continue
        if lim > 0:
            db().execute("INSERT INTO orcamentos(categoria, limite) VALUES (?,?)", (cat, lim))
    db().commit()
    return jsonify({"ok": True})


# ------------------------------------------------------------------ análise
def brl(v):
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if v < 0 else ''}R$ {s}"


@app.get("/api/analise")
def api_analise():
    mes = request.args.get("mes")
    if not mes:
        r = db().execute("SELECT MAX(mes) FROM lancamentos").fetchone()
        mes = r[0]
    if not mes:
        return jsonify({"vazio": True})

    # histórico: 12 meses até o selecionado
    meses_hist = [mes_anterior(mes, i) for i in range(11, -1, -1)]
    por_mes_cat = defaultdict(lambda: defaultdict(float))
    for r in db().execute(
            f"SELECT mes, categoria, SUM(valor) v FROM lancamentos WHERE mes IN ({','.join('?' * 12)}) "
            "GROUP BY mes, categoria", meses_hist):
        por_mes_cat[r["mes"]][r["categoria"]] = r["v"]
    meses_com_dados = [m for m in meses_hist if por_mes_cat.get(m)]
    anteriores = [m for m in meses_com_dados if m < mes][-3:]

    atual = por_mes_cat.get(mes, {})
    total_atual = sum(atual.values())
    cats = set(atual)
    for m in anteriores:
        cats |= set(por_mes_cat[m])

    categorias = []
    for c in cats:
        v = atual.get(c, 0.0)
        hist = [por_mes_cat[m].get(c, 0.0) for m in anteriores]
        media = statistics.mean(hist) if hist else None
        ant = por_mes_cat[anteriores[-1]].get(c, 0.0) if anteriores else None
        var = ((v - media) / media * 100) if media else None
        categorias.append({"categoria": c, "valor": round(v, 2), "media": round(media, 2) if media is not None else None,
                           "anterior": round(ant, 2) if ant is not None else None,
                           "variacao": round(var, 1) if var is not None else None,
                           "delta": round(v - media, 2) if media is not None else None,
                           "participacao": round(v / total_atual * 100, 1) if total_atual else 0})
    categorias.sort(key=lambda x: -x["valor"])

    total_media = statistics.mean([sum(por_mes_cat[m].values()) for m in anteriores]) if anteriores else None

    lancs = [dict(r) for r in db().execute("SELECT * FROM lancamentos WHERE mes=?", (mes,))]
    sugestoes = gerar_sugestoes(mes, lancs, categorias, total_atual, total_media, anteriores)

    # parcelas futuras
    projecao = defaultdict(float)
    for l in lancs:
        if l["parcela"]:
            n, t = map(int, l["parcela"].split("/"))
            for k in range(1, t - n + 1):
                if k <= 12:
                    projecao[mes_seguinte(mes, k)] += l["valor"]

    return jsonify({
        "mes": mes,
        "total": round(total_atual, 2),
        "total_media": round(total_media, 2) if total_media is not None else None,
        "total_anterior": round(sum(por_mes_cat[anteriores[-1]].values()), 2) if anteriores else None,
        "qtd": len(lancs),
        "meses_comparados": anteriores,
        "categorias": categorias,
        "historico": [{"mes": m, "total": round(sum(por_mes_cat[m].values()), 2),
                       "cats": {k: round(v, 2) for k, v in por_mes_cat[m].items()}} for m in meses_hist
                      if m >= (meses_com_dados[0] if meses_com_dados else mes)],
        "parcelas_futuras": [{"mes": m, "valor": round(v, 2)} for m, v in sorted(projecao.items())],
        "sugestoes": sugestoes,
    })


def gerar_sugestoes(mes, lancs, categorias, total, total_media, anteriores):
    s = []
    orc = {r["categoria"]: r["limite"] for r in db().execute("SELECT * FROM orcamentos")}

    def top_estab(cat, n=3):
        acc = defaultdict(float)
        for l in lancs:
            if l["categoria"] == cat and l["valor"] > 0:
                acc[re.sub(r"\s+\d{1,2}/\d{1,2}\b", "", l["descricao"]).strip()] += l["valor"]
        return sorted(acc.items(), key=lambda x: -x[1])[:n]

    # 1. Total do mês
    if total_media:
        dif = total - total_media
        pct = dif / total_media * 100
        if pct > 10:
            s.append({"tipo": "alerta", "titulo": f"Mês {pct:.0f}% acima da média",
                      "texto": f"Você gastou {brl(total)}, {brl(dif)} a mais que a média dos últimos "
                               f"{len(anteriores)} mês(es) ({brl(total_media)})."})
        elif pct < -5:
            s.append({"tipo": "positivo", "titulo": f"Mês {abs(pct):.0f}% abaixo da média",
                      "texto": f"Economia de {brl(-dif)} em relação à média ({brl(total_media)}). Que tal separar esse valor para uma reserva?"})

    # 2. Categorias subindo / descendo
    for c in categorias:
        if c["variacao"] is None or c["media"] is None:
            continue
        if c["variacao"] >= 20 and c["delta"] >= 50:
            tops = top_estab(c["categoria"])
            detalhe = ", ".join(f"{n} ({brl(v)})" for n, v in tops)
            texto = f"{brl(c['valor'])} neste mês contra média de {brl(c['media'])}."
            if detalhe:
                texto += f" Maiores gastos: {detalhe}."
            s.append({"tipo": "alerta", "titulo": f"{c['categoria']} subiu {c['variacao']:.0f}%", "texto": texto})
        elif c["variacao"] <= -20 and c["delta"] <= -50:
            s.append({"tipo": "positivo", "titulo": f"{c['categoria']} caiu {abs(c['variacao']):.0f}%",
                      "texto": f"{brl(c['valor'])} contra média de {brl(c['media'])}. Boa! Economia de {brl(-c['delta'])}."})

    # 3. Novas categorias com valor relevante
    for c in categorias:
        if anteriores and c["media"] == 0 and c["valor"] >= 100:
            s.append({"tipo": "info", "titulo": f"Gasto novo em {c['categoria']}",
                      "texto": f"{brl(c['valor'])} numa categoria sem gastos nos meses anteriores."})

    # 4. Delivery
    rest = next((c for c in categorias if c["categoria"] == "Restaurantes e Delivery"), None)
    if rest and total and rest["participacao"] >= 15:
        qtd = sum(1 for l in lancs if l["categoria"] == "Restaurantes e Delivery" and l["valor"] > 0)
        s.append({"tipo": "dica", "titulo": "Restaurantes e delivery pesam no orçamento",
                  "texto": f"{rest['participacao']:.0f}% do mês ({brl(rest['valor'])} em {qtd} compras). "
                           f"Cortar metade dos pedidos economizaria cerca de {brl(rest['valor'] / 2)} por mês "
                           f"({brl(rest['valor'] * 6)} por ano)."})

    # 5. Assinaturas recorrentes
    if anteriores:
        chaves_ant = defaultdict(set)
        for r in db().execute(f"SELECT mes, descricao, valor FROM lancamentos WHERE mes IN ({','.join('?' * len(anteriores))})",
                              anteriores):
            chaves_ant[(chave_estabelecimento(r["descricao"]), round(r["valor"]))].add(r["mes"])
        recorrentes = []
        for l in lancs:
            if l["parcela"] or l["valor"] <= 0:
                continue
            k = (chave_estabelecimento(l["descricao"]), round(l["valor"]))
            if k[0] and len(chaves_ant.get(k, ())) >= min(2, len(anteriores)):
                recorrentes.append(l)
        if recorrentes:
            soma = sum(l["valor"] for l in recorrentes)
            nomes = ", ".join(sorted({l["descricao"][:28] for l in recorrentes})[:8])
            s.append({"tipo": "dica", "titulo": f"{len(recorrentes)} cobranças recorrentes ({brl(soma)}/mês)",
                      "texto": f"Revise se ainda usa todas: {nomes}. Juntas custam {brl(soma * 12)} por ano."})

    # 6. Parcelas que seguem
    parc = [l for l in lancs if l["parcela"] and int(l["parcela"].split("/")[0]) < int(l["parcela"].split("/")[1])]
    if parc:
        prox = sum(l["valor"] for l in parc)
        restante = sum(l["valor"] * (int(l["parcela"].split("/")[1]) - int(l["parcela"].split("/")[0])) for l in parc)
        s.append({"tipo": "info", "titulo": f"{brl(prox)} já comprometidos no próximo mês",
                  "texto": f"{len(parc)} compras parceladas continuam. Ainda faltam {brl(restante)} no total. "
                           "Evite novos parcelamentos até algumas terminarem."})

    # 7. Pequenas compras
    pequenas = [l for l in lancs if 0 < l["valor"] < 30]
    if len(pequenas) >= 15:
        soma = sum(l["valor"] for l in pequenas)
        s.append({"tipo": "dica", "titulo": f"{len(pequenas)} compras pequenas somam {brl(soma)}",
                  "texto": "Gastos abaixo de R$ 30 parecem pouco sozinhos, mas juntos fazem diferença. "
                           "Vale definir um limite semanal para eles."})

    # 8. Orçamentos estourados
    for c in categorias:
        lim = orc.get(c["categoria"])
        if lim and c["valor"] > lim:
            s.append({"tipo": "alerta", "titulo": f"Orçamento de {c['categoria']} estourado",
                      "texto": f"Limite {brl(lim)}, gasto {brl(c['valor'])} ({brl(c['valor'] - lim)} acima)."})
        elif lim and c["valor"] > lim * 0.85:
            s.append({"tipo": "info", "titulo": f"{c['categoria']} perto do limite",
                      "texto": f"{brl(c['valor'])} de {brl(lim)} ({c['valor'] / lim * 100:.0f}%)."})

    # 9. Possíveis cobranças duplicadas
    vistos = defaultdict(list)
    for l in lancs:
        vistos[(l["data"], l["descricao"].strip().lower(), l["valor"])].append(l)
    dups = [v[0] for v in vistos.values() if len(v) > 1 and v[0]["valor"] > 0]
    if dups:
        s.append({"tipo": "alerta", "titulo": "Possível cobrança duplicada",
                  "texto": "Confira: " + "; ".join(f"{d['descricao']} {brl(d['valor'])} em {d['data'][8:]}/{d['data'][5:7]}"
                                                   for d in dups[:5]) + "."})

    # 10. Encargos
    enc = next((c for c in categorias if c["categoria"] == "Serviços Financeiros"), None)
    if enc and enc["valor"] > 0:
        s.append({"tipo": "alerta", "titulo": f"{brl(enc['valor'])} em juros, tarifas ou seguros",
                  "texto": "Esse dinheiro não compra nada. Peça isenção de anuidade, cancele seguros que não usa "
                           "e evite pagar só o mínimo da fatura."})

    # 11. Muito em "Outros"
    outros = next((c for c in categorias if c["categoria"] == "Outros"), None)
    if outros and outros["participacao"] >= 20:
        s.append({"tipo": "info", "titulo": f"{outros['participacao']:.0f}% está em \"Outros\"",
                  "texto": "Recategorize alguns lançamentos na aba Lançamentos: o app aprende e aplica nos próximos meses."})

    # 12. Maior gasto único
    maiores = sorted((l for l in lancs if l["valor"] > 0), key=lambda l: -l["valor"])[:1]
    if maiores and total and maiores[0]["valor"] / total >= 0.15:
        m = maiores[0]
        s.append({"tipo": "info", "titulo": "Um gasto concentrou boa parte do mês",
                  "texto": f"{m['descricao']} ({brl(m['valor'])}) foi {m['valor'] / total * 100:.0f}% do total."})

    if not anteriores:
        s.append({"tipo": "info", "titulo": "Importe mais meses para comparar",
                  "texto": "Com pelo menos 2 meses o app mostra o que está subindo ou descendo. Com 3 ou mais, a média fica mais confiável."})
    ordem = {"alerta": 0, "dica": 1, "info": 2, "positivo": 3}
    return sorted(s, key=lambda x: ordem[x["tipo"]])



# ------------------------------------------------------------------ impacto na renda
NECESSIDADES = {"Mercado", "Casa e Contas", "Saúde", "Transporte", "Combustível", "Educação", "Veículo",
                "Impostos e Taxas", "Serviços Financeiros", "Pets"}


def _renda_mes(mes):
    r = db().execute("SELECT COALESCE(SUM(liquido),0) l, COALESCE(SUM(bruto),0) b, COUNT(*) n "
                     "FROM rendas WHERE mes_uso=?", (mes,)).fetchone()
    return r["l"], r["b"], r["n"]


@app.get("/api/impacto")
def api_impacto():
    mes = request.args.get("mes")
    if not mes:
        return jsonify({"vazio": True})
    renda, bruto, n_rendas = _renda_mes(mes)
    cats = {r["categoria"]: r["v"] for r in db().execute(
        "SELECT categoria, SUM(valor) v FROM lancamentos WHERE mes=? GROUP BY categoria", (mes,))}
    gastos = sum(cats.values())

    # histórico de 12 meses
    hist = []
    for i in range(11, -1, -1):
        m = mes_anterior(mes, i)
        rl, _, _ = _renda_mes(m)
        g = db().execute("SELECT COALESCE(SUM(valor),0) FROM lancamentos WHERE mes=?", (m,)).fetchone()[0]
        hist.append({"mes": m, "renda": round(rl, 2), "gastos": round(g, 2), "saldo": round(rl - g, 2)})
    hist_validos = [h for h in hist if h["renda"] or h["gastos"]]
    primeiro = hist_validos[0]["mes"] if hist_validos else mes
    hist = [h for h in hist if h["mes"] >= primeiro]
    com_ambos = [h for h in hist if h["renda"] and h["gastos"] and h["mes"] <= mes]
    media_gastos = statistics.mean([h["gastos"] for h in hist if h["gastos"]][-3:]) if any(h["gastos"] for h in hist) else 0
    media_saldo = statistics.mean([h["saldo"] for h in com_ambos][-3:]) if com_ambos else None

    dia_trabalho = renda / 22 if renda else None  # 22 dias úteis
    categorias = []
    for c, v in sorted(cats.items(), key=lambda x: -x[1]):
        categorias.append({"categoria": c, "valor": round(v, 2), "grupo": "necessidade" if c in NECESSIDADES else "desejo",
                           "pct_renda": round(v / renda * 100, 1) if renda else None,
                           "dias_trabalho": round(v / dia_trabalho, 1) if dia_trabalho else None})
    nec = sum(c["valor"] for c in categorias if c["grupo"] == "necessidade")
    des = sum(c["valor"] for c in categorias if c["grupo"] == "desejo")
    saldo = renda - gastos

    # parcelas já comprometidas nos próximos meses
    proj = defaultdict(float)
    for l in db().execute("SELECT valor, parcela FROM lancamentos WHERE mes=? AND parcela IS NOT NULL", (mes,)):
        n, t = map(int, l["parcela"].split("/"))
        for k in range(1, t - n + 1):
            if k <= 12:
                proj[mes_seguinte(mes, k)] += l["valor"]
    parcelas = [{"mes": m, "valor": round(v, 2), "pct_renda": round(v / renda * 100, 1) if renda else None}
                for m, v in sorted(proj.items())]

    # descontos do contracheque
    desc_itens = defaultdict(float)
    desc_total = bruto_cc = 0.0
    for r in db().execute("SELECT bruto, descontos, itens FROM rendas WHERE mes_uso=? AND tipo='contracheque'", (mes,)):
        desc_total += r["descontos"] or 0
        bruto_cc += r["bruto"] or 0
        for k, v in (json.loads(r["itens"] or "{}").get("descontos") or {}).items():
            desc_itens[k] += v
    outros_desc = desc_total - sum(desc_itens.values())
    if outros_desc > 0.5:
        desc_itens["Outros descontos"] += outros_desc

    s = []
    if not n_rendas:
        s.append({"tipo": "info", "titulo": "Sem renda neste mês",
                  "texto": "Arraste o contracheque deste período (ou lance a renda manualmente abaixo) para ver o impacto dos gastos."})
    else:
        pct = gastos / renda * 100
        if saldo < 0:
            s.append({"tipo": "alerta", "titulo": f"Gastos passaram a renda em {brl(-saldo)}",
                      "texto": f"Você gastou {pct:.0f}% do que recebeu. A diferença saiu de reservas, limite do cartão ou "
                               "vai virar dívida. Priorize cortar desejos até o saldo voltar a ficar positivo."})
        elif pct > 90:
            s.append({"tipo": "alerta", "titulo": f"{pct:.0f}% da renda já está comprometida",
                      "texto": f"Sobraram só {brl(saldo)}. Qualquer imprevisto vai para o cartão."})
        poup = saldo / renda * 100
        if 0 <= poup < 20:
            meta = renda * 0.20
            s.append({"tipo": "dica", "titulo": f"Você está poupando {poup:.0f}% da renda",
                      "texto": f"A meta comum é 20% ({brl(meta)}). Para chegar lá, faltam {brl(meta - saldo)} de cortes por mês."})
        elif poup >= 20:
            s.append({"tipo": "positivo", "titulo": f"Sobrou {poup:.0f}% da renda ({brl(saldo)})",
                      "texto": "Ótimo. Separe esse valor logo que receber (reserva ou investimento) para ele não virar gasto."})
        if des > renda * 0.30:
            tops = [c for c in categorias if c["grupo"] == "desejo"][:3]
            s.append({"tipo": "dica", "titulo": f"Desejos usam {des / renda * 100:.0f}% da renda (meta: 30%)",
                      "texto": f"{brl(des - renda * 0.30)} acima da meta. Maiores: " +
                               ", ".join(f"{c['categoria']} ({brl(c['valor'])})" for c in tops) + "."})
        if nec > renda * 0.50:
            s.append({"tipo": "info", "titulo": f"Necessidades usam {nec / renda * 100:.0f}% da renda (meta: 50%)",
                      "texto": "Custos fixos altos tiram sua margem. Vale renegociar planos (internet, celular, seguro) e comparar preços de mercado."})
        for c in [c for c in categorias if c["grupo"] == "desejo" and c["dias_trabalho"] and c["dias_trabalho"] >= 1.5][:2]:
            s.append({"tipo": "info", "titulo": f"{c['categoria']} custou {str(c['dias_trabalho']).replace('.', ',')} dias de trabalho",
                      "texto": f"{brl(c['valor'])} equivalem a {c['pct_renda']:.0f}% do seu salário líquido do mês."})
        if parcelas and parcelas[0]["pct_renda"] and parcelas[0]["pct_renda"] >= 20:
            s.append({"tipo": "alerta", "titulo": f"Parcelas já levam {parcelas[0]['pct_renda']:.0f}% da próxima renda",
                      "texto": f"{brl(parcelas[0]['valor'])} já estão comprometidos antes de você gastar qualquer coisa. "
                               "Evite parcelar até esse número cair abaixo de 15%."})
        if desc_total and bruto_cc:
            s.append({"tipo": "info", "titulo": f"{desc_total / bruto_cc * 100:.0f}% do bruto fica nos descontos",
                      "texto": f"De {brl(bruto_cc)} brutos, {brl(desc_total)} são descontados em folha. "
                               "Confira se vale-transporte, plano e outros descontos ainda fazem sentido para você."})
        if media_gastos:
            reserva = media_gastos * 6
            if media_saldo and media_saldo > 0:
                meses = reserva / media_saldo
                s.append({"tipo": "dica", "titulo": "Reserva de emergência",
                          "texto": f"O ideal é ter 6 meses de gastos guardados ({brl(reserva)}). Guardando a sobra média "
                                   f"de {brl(media_saldo)}/mês, você chega lá em cerca de {meses:.0f} meses."})
            elif media_saldo is not None:
                s.append({"tipo": "alerta", "titulo": "Sem sobra para montar reserva",
                          "texto": f"Na média recente os gastos superam a renda. Meta de reserva: {brl(reserva)} (6 meses de gastos)."})
    ordem = {"alerta": 0, "dica": 1, "info": 2, "positivo": 3}
    s.sort(key=lambda x: ordem[x["tipo"]])

    return jsonify({
        "mes": mes, "renda": round(renda, 2), "bruto": round(bruto, 2), "n_rendas": n_rendas,
        "gastos": round(gastos, 2), "saldo": round(saldo, 2),
        "comprometimento": round(gastos / renda * 100, 1) if renda else None,
        "necessidades": round(nec, 2), "desejos": round(des, 2),
        "categorias": categorias, "historico": hist, "parcelas": parcelas,
        "descontos": {k: round(v, 2) for k, v in sorted(desc_itens.items(), key=lambda x: -x[1])},
        "descontos_total": round(desc_total, 2), "bruto_contracheque": round(bruto_cc, 2), "dia_trabalho": round(dia_trabalho, 2) if dia_trabalho else None,
        "media_gastos": round(media_gastos, 2), "sugestoes": s,
    })


iniciar_db()  # cria as tabelas também quando roda via gunicorn (Docker)

if __name__ == "__main__":
    porta = int(os.environ.get("PORTA", 5050))
    if not os.environ.get("SEM_NAVEGADOR"):
        Timer(1.2, lambda: webbrowser.open(f"http://localhost:{porta}")).start()
    print(f"\n  Meus Gastos rodando em http://localhost:{porta}  (Ctrl+C para sair)\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=porta, debug=False)
