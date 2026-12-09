"""Leitura de contracheques / holerites (PDF com texto ou imagem via OCR)."""
import re
from datetime import date
from itertools import combinations

from parsers import _sem_acento, parse_valor

MESES_NOME = {"janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
              "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12}
MESES_ABREV = {"jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6, "jul": 7, "ago": 8, "set": 9,
               "out": 10, "nov": 11, "dez": 12}

SINAIS = ["contracheque", "contra-cheque", "contra cheque", "holerite", "recibo de pagamento de salario",
          "demonstrativo de pagamento", "demonstrativo de rendimentos", "folha de pagamento", "proventos",
          "vencimentos e descontos", "liquido a receber", "valor liquido", "salario base", "total de descontos",
          "total de vencimentos", "base calc. fgts", "base de calculo do fgts", "fgts do mes", "remuneracao"]

DINHEIRO = r"\d{1,3}(?:\.\d{3})*,\d{2}"

DESCONTOS = [  # (rótulo exibido, palavras)
    ("INSS", ["inss"]), ("Imposto de Renda", ["irrf", "imposto de renda", "i.r.r.f", "ir fonte"]),
    ("Vale-transporte", ["vale transporte", "vale-transporte", "v.transporte", "vt "]),
    ("Plano de saúde", ["plano de saude", "assistencia medica", "assist. medica", "unimed", "amil",
                        "bradesco saude", "sulamerica", "coparticipacao", "plano odont", "odontolog"]),
    ("Vale-refeição/alimentação", ["vale refeicao", "vale alimentacao", "v.refeicao", "v.alimentacao",
                                   "refeicao", "alimentacao"]),
    ("Empréstimo consignado", ["consignado", "emprestimo", "credito pessoal"]),
    ("Pensão", ["pensao"]), ("Contribuição sindical", ["sindical", "sindicato", "contrib. assist", "assistencial"]),
    ("Adiantamento", ["adiantamento", "antecipacao"]), ("Faltas/atrasos", ["falta", "atraso"]),
    ("Previdência privada", ["previdencia privada", "prev. privada", "fundo de pensao", "funpresp"]),
    ("Previdência (servidor)", ["rpps", "previdencia", "contrib. previd", "plano seguridade"]),
]
PROVENTOS = [
    ("Salário", ["salario", "vencimento basico", "vencimento base", "subsidio", "soldo"]),
    ("Horas extras", ["hora extra", "horas extras", "h.extra", "he 50", "he 100"]),
    ("Adicionais", ["adicional", "insalubridade", "periculosidade", "noturno", "gratificacao", "triênio",
                    "trienio", "quinquenio", "anuenio"]),
    ("Comissões/prêmios", ["comissao", "premio", "bonus", "plr", "participacao nos lucros"]),
    ("Férias", ["ferias", "1/3"]), ("13º salário", ["13", "decimo terceiro", "gratificacao natalina"]),
    ("DSR", ["dsr", "descanso semanal", "repouso remunerado"]),
    ("Auxílios", ["auxilio", "ajuda de custo"]),
]


def eh_contracheque(texto: str) -> bool:
    t = _sem_acento(texto)
    pontos = sum(1 for s in SINAIS if s in t)
    forte = any(s in t for s in ("contracheque", "contra-cheque", "holerite", "recibo de pagamento de salario",
                                 "demonstrativo de pagamento"))
    # faturas de cartão não têm "proventos"/"fgts"/"inss"
    return forte or pontos >= 3


def _valores(txt):
    return [parse_valor(v) for v in re.findall(DINHEIRO, txt)]


def _primeiro_valor_apos(t, padroes, janela=220):
    for p in padroes:
        for m in re.finditer(p, t):
            vs = [v for v in _valores(t[m.end():m.end() + janela]) if v]
            if vs:
                return vs[0], m.start()
    return None, None


def _competencia(t: str):
    for rx in (r"(?:competencia|referencia|mes\s*/\s*ano|mes de referencia|periodo|folha (?:de|do mes))"
               r"[^\d\n]{0,40}(\d{1,2})\s*/\s*(\d{4})",):
        m = re.search(rx, t)
        if m and 1 <= int(m.group(1)) <= 12:
            return int(m.group(2)), int(m.group(1))
    m = re.search(r"\b(" + "|".join(MESES_NOME) + r")\s*(?:de\s*|/\s*)?(\d{4})\b", t)
    if m:
        return int(m.group(2)), MESES_NOME[m.group(1)]
    m = re.search(r"\b(" + "|".join(MESES_ABREV) + r")\s*/\s*(\d{4})\b", t)
    if m:
        return int(m.group(2)), MESES_ABREV[m.group(1)]
    m = re.search(r"\b(0[1-9]|1[0-2])\s*/\s*(20\d{2})\b", t)
    if m:
        return int(m.group(2)), int(m.group(1))
    return None


def _fonte(texto: str) -> str:
    t = _sem_acento(texto)
    m = re.search(r"(?:empresa|empregador|razao social|orgao|empregadora)\s*[:\-]?\s*([^\n]{3,60})", t)
    if m:
        nome = re.sub(r"\b(cnpj|cpf)\b.*", "", m.group(1)).strip(" :-|")
        if len(nome) >= 3:
            return nome.upper()[:50]
    for linha in texto.splitlines():
        l = linha.strip()
        if len(l) >= 4 and not any(s in _sem_acento(l) for s in SINAIS) and re.search(r"[A-Za-z]{3}", l):
            return re.sub(r"\s*(CNPJ|CPF).*", "", l)[:50]
    return "Contracheque"


def _itens(texto: str):
    descontos, proventos = {}, {}
    for linha in texto.splitlines():
        t = _sem_acento(linha)
        if re.search(r"base\s*(de\s*)?c[a-z]*l|base\s*(inss|fgts|irrf|ir)\b|fgts|total|liquido", t):
            continue
        vs = [v for v in _valores(linha) if v]
        if not vs:
            continue
        valor = vs[-1]
        for rotulo, palavras in DESCONTOS:
            if any(p in f" {t} " for p in palavras):
                descontos[rotulo] = round(descontos.get(rotulo, 0) + valor, 2)
                break
        else:
            for rotulo, palavras in PROVENTOS:
                if any(p in t for p in palavras):
                    proventos[rotulo] = round(proventos.get(rotulo, 0) + valor, 2)
                    break
    return descontos, proventos


def parse_contracheque(texto: str, nome_arquivo="", referencia=None):
    t = _sem_acento(texto)
    liquido, _ = _primeiro_valor_apos(t, [r"liquido\s*a\s*(?:receber|creditar)", r"valor\s*liquido",
                                          r"total\s*liquido", r"liquido\s*do\s*mes", r"\bliquido\b"])
    bruto, _ = _primeiro_valor_apos(t, [r"total\s*(?:de|dos)?\s*(?:vencimentos|proventos)", r"total\s*bruto",
                                        r"salario\s*bruto", r"remuneracao\s*bruta", r"rendimentos\s*brutos",
                                        r"total\s*de\s*rendimentos"])
    descontos, _ = _primeiro_valor_apos(t, [r"total\s*(?:de|dos)?\s*descontos", r"descontos\s*totais"])

    # Consistência bruto - descontos = líquido (layouts em tabela costumam embaralhar a ordem)
    todos = sorted({v for v in _valores(t) if v and v > 0}, reverse=True)
    def ok(b, d, l):
        return b and d is not None and l and abs(b - d - l) < 0.05
    if not ok(bruto, descontos, liquido):
        achou = None
        if liquido:
            for b in todos:
                if b > liquido and round(b - liquido, 2) in {round(x, 2) for x in todos}:
                    achou = (b, round(b - liquido, 2), liquido)
                    break
        if not achou:
            for b, d in combinations(todos[:40], 2):
                l = round(b - d, 2)
                if l > 0.3 * b and l in {round(x, 2) for x in todos} and l != d:
                    achou = (b, d, l)
                    break
        if achou:
            bruto, descontos, liquido = achou
    if not liquido and bruto and descontos is not None:
        liquido = round(bruto - descontos, 2)
    if not liquido:
        raise ValueError("Reconheci um contracheque, mas não achei o valor líquido. "
                         "Lance a renda manualmente na aba Renda & Impacto.")
    if not bruto:
        bruto = liquido
    if descontos is None:
        descontos = round(bruto - liquido, 2)

    comp = referencia or _competencia(t)
    if not comp:
        m = re.search(r"(20\d{2})[-_.]?(0[1-9]|1[0-2])", nome_arquivo)
        comp = (int(m.group(1)), int(m.group(2))) if m else (date.today().year, date.today().month)
    itens_desc, itens_prov = _itens(texto)
    return {"competencia": f"{comp[0]:04d}-{comp[1]:02d}", "fonte": _fonte(texto),
            "bruto": round(bruto, 2), "descontos": round(descontos, 2), "liquido": round(liquido, 2),
            "itens": {"descontos": itens_desc, "proventos": itens_prov}}
