"""Leitura de faturas e extratos: PDF, CSV, OFX e XLSX.

Cada parser devolve (lista_de_lancamentos, mes_referencia_detectado_ou_None).
Lançamento: {"data": "YYYY-MM-DD", "descricao": str, "valor": float, "parcela": "03/10" | None}
Valor positivo = gasto; negativo = estorno/crédito.
"""
import csv
import io
import re
from collections import Counter
from datetime import date

MESES_ABREV = {"jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "may": 5,
               "jun": 6, "jul": 7, "ago": 8, "aug": 8, "set": 9, "sep": 9, "out": 10, "oct": 10,
               "nov": 11, "dez": 12, "dec": 12}

IGNORAR = re.compile(
    r"pagamento|pgto|saldo anterior|saldo em|total d|total a pagar|total da fatura|limite|"
    r"credito rotativo dispon|pagto|valor minimo|pagamento minimo|resumo|vencimento|"
    r"fatura anterior|saldo (devedor|credor)|lancamentos? (atuais|nacionais|internacionais)$",
    re.I,
)

VALOR_RE = r"-?\s?(?:R\$\s?)?-?\s?\d{1,3}(?:\.\d{3})*,\d{2}|-?\s?(?:R\$\s?)?-?\s?\d+,\d{2}"


def parse_valor(txt) -> float | None:
    if txt is None:
        return None
    if isinstance(txt, (int, float)):
        return float(txt)
    s = str(txt).strip().replace("\u2212", "-").replace("\u2013", "-")
    s = re.sub(r"(?i)(us|r)\$", "", s).replace(" ", "").replace("\u00a0", "")
    if not s:
        return None
    neg = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-()+")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def _sem_acento(t: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()


def ano_para(mes_tx: int, ref: tuple[int, int]) -> int:
    ano_ref, mes_ref = ref
    return ano_ref - 1 if mes_tx > mes_ref else ano_ref


def extrair_parcela(desc: str):
    m = re.search(r"(?:parc(?:ela)?\.?\s*)?\b(\d{1,2})\s*/\s*(\d{1,2})\b", desc, re.I)
    if m and 1 <= int(m.group(1)) <= int(m.group(2)) <= 48:
        return f"{int(m.group(1)):02d}/{int(m.group(2)):02d}"
    return None


def parse_data(txt: str) -> date | None:
    txt = str(txt).strip()[:19]
    for rx, ordem in ((r"(\d{2})/(\d{2})/(\d{4})", "dmy"), (r"(\d{4})-(\d{2})-(\d{2})", "ymd"),
                      (r"(\d{2})/(\d{2})/(\d{2})\b", "dmy2"), (r"(\d{2})-(\d{2})-(\d{4})", "dmy"),
                      (r"(\d{2})\.(\d{2})\.(\d{4})", "dmy")):
        m = re.search(rx, txt)
        if m:
            a, b, c = (int(x) for x in m.groups())
            try:
                if ordem == "ymd":
                    return date(a, b, c)
                if ordem == "dmy2":
                    return date(2000 + c, b, a)
                return date(c, b, a)
            except ValueError:
                return None
    return None


# ----------------------------------------------------------------- PDF
def detectar_referencia(texto: str):
    t = _sem_acento(texto)
    m = re.search(r"vencimento[^\d]{0,40}(\d{2})/(\d{2})/(\d{2,4})", t)
    if not m:
        cand = []
        for mv in re.finditer(r"vencimento", t):
            cand += [parse_data(x) for x in re.findall(r"\b\d{2}/\d{2}/\d{4}\b", t[mv.end():mv.end() + 250])]
        cand = [d for d in cand if d]
        if cand:
            d = max(cand)
            return (d.year, d.month)
    if not m:
        m = re.search(r"vence(?:\s+em)?[^\d]{0,20}(\d{2})/(\d{2})/(\d{2,4})", t)
    if m:
        ano = int(m.group(3))
        ano = ano + 2000 if ano < 100 else ano
        return (ano, int(m.group(2)))
    m = re.search(r"vencimento[^\d]{0,40}(\d{2})\s+(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)[a-z]*\s+(\d{4})", t)
    if m:
        return (int(m.group(3)), MESES_ABREV[m.group(2)])
    return None


LINHA_DDMM = re.compile(rf"^\s*(\d{{2}})/(\d{{2}})(?:/(\d{{2,4}}))?\s+(.+?)\s+({VALOR_RE})\s*(-|cr|c)?\s*$", re.I)
LINHA_DD_MES = re.compile(
    rf"^\s*(\d{{2}})\s+(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)\.?\s+(.+?)\s+({VALOR_RE})\s*(-)?\s*$", re.I)


def texto_pdf(dados: bytes) -> str:
    """Texto do PDF; se for só imagem, usa OCR."""
    import pdfplumber
    with pdfplumber.open(io.BytesIO(dados)) as pdf:
        texto = "\n".join((p.extract_text() or "") for p in pdf.pages)
    if len(texto.strip()) < 30:
        texto = ocr_pdf(dados)
    return texto


def parse_pdf(dados: bytes, referencia=None, texto=None):
    texto = texto if texto is not None else texto_pdf(dados)
    linhas = texto.splitlines()
    ref = referencia or detectar_referencia(texto)

    brutos = []
    for linha in linhas:
        linha = linha.replace("\u2212", "-").replace("\u2013", "-")
        m = LINHA_DDMM.match(linha)
        if m:
            dia, mes, ano, desc, val, sufixo = m.groups()
            dia, mes = int(dia), int(mes)
            if not (1 <= dia <= 31 and 1 <= mes <= 12):
                continue
            ano = (int(ano) + 2000 if ano and len(ano) == 2 else int(ano)) if ano else None
        else:
            m = LINHA_DD_MES.match(_sem_acento(linha))
            if not m:
                continue
            dia, mes_txt, _, _, sufixo = m.groups()
            # descrição e valor vêm da linha original (com acentos e maiúsculas)
            mv = re.search(rf"({VALOR_RE})\s*-?\s*$", linha, re.I)
            val = mv.group(1) if mv else ""
            desc = re.sub(r"^\s*\d{2}\s+\w{3}\.?\s+", "", linha)
            desc = re.sub(rf"\s+({VALOR_RE})\s*-?\s*$", "", desc, flags=re.I)
            dia, mes, ano = int(dia), MESES_ABREV[mes_txt.lower()], None
        desc = re.sub(r"^[•*·.\s]*\d{4}\s+", "", desc)          # "•••• 4430" (final do cartão)
        desc = re.sub(r"\s{2,}", " ", desc).strip(" -")
        if IGNORAR.search(_sem_acento(desc)):
            continue
        valor = parse_valor(val)
        if valor is None or valor == 0:
            continue
        if sufixo:
            valor = -abs(valor)
        brutos.append((dia, mes, ano, desc, valor))

    if not brutos:
        conta = detectar_conta_unica(texto)
        if conta:
            d = date.fromisoformat(conta["data"])
            return [conta], referencia or (d.year, d.month)
        raise ValueError("Não encontrei lançamentos neste PDF. Se puder, exporte a fatura em CSV ou OFX pelo app do banco.")

    if not ref:
        # mês mais frequente; a fatura geralmente fecha no mês seguinte ao da maioria das compras
        mes_comum = Counter(b[1] for b in brutos).most_common(1)[0][0]
        anos = [b[2] for b in brutos if b[2]]
        ano = Counter(anos).most_common(1)[0][0] if anos else date.today().year
        ref = (ano + (1 if mes_comum == 12 else 0), mes_comum % 12 + 1)

    out = []
    for dia, mes, ano, desc, valor in brutos:
        ano = ano or ano_para(mes, ref)
        try:
            d = date(ano, mes, dia)
        except ValueError:
            continue
        out.append({"data": d.isoformat(), "descricao": desc, "valor": round(valor, 2),
                    "parcela": extrair_parcela(desc)})
    return out, ref


def ocr_pdf(dados: bytes) -> str:
    """PDF que é só imagem (conta escaneada/gerada como figura): lê com Tesseract."""
    try:
        import pypdfium2 as pdfium
        import pytesseract
        pytesseract.get_tesseract_version()
    except Exception:  # noqa: BLE001
        raise ValueError("Este PDF é uma imagem e precisa de OCR. No Docker isso já vem pronto; "
                         "rodando direto no Windows, instale o Tesseract (com o idioma português) "
                         "e o pacote pytesseract, ou lance o valor manualmente.")
    pdf = pdfium.PdfDocument(dados)
    partes = []
    for i in range(min(len(pdf), 4)):
        img = pdf[i].render(scale=300 / 72).to_pil()
        partes.append(pytesseract.image_to_string(img, lang="por+eng"))
    texto = "\n".join(partes)
    if len(texto.strip()) < 30:
        raise ValueError("Não consegui ler o texto deste PDF.")
    return texto


EMISSORES = ["light", "enel", "cedae", "aguas do rio", "igua", "naturgy", "comgas", "sabesp", "copasa",
             "cemig", "copel", "cpfl", "coelba", "celpe", "cosern", "energisa", "equatorial", "neoenergia",
             "claro", "vivo", "tim", "oi", "nio", "sky", "algar", "porto seguro", "unimed", "amil",
             "sulamerica", "bradesco saude", "condominio", "iptu", "ipva", "detran"]


def detectar_conta_unica(texto: str):
    """Conta de consumo (luz, água, telefone, boleto): vira 1 lançamento com o total e o vencimento."""
    t = _sem_acento(texto)
    total = None
    for rot in (r"total\s*a\s*pagar", r"valor\s*a\s*pagar", r"valor\s*do\s*documento", r"valor\s*cobrado",
                r"total\s*da\s*conta", r"valor\s*total"):
        m = re.search(rot + r".{0,300}?(?:r\$|\*{3,})\s*(\d{1,3}(?:\.\d{3})*,\d{2})", t, re.S)
        if m:
            total = parse_valor(m.group(1))
            break
    if not total:
        return None
    # datas logo depois de cada "vencimento"; fica com a mais tardia (evita datas de emissão/protocolo)
    cand = []
    for mv in re.finditer(r"vencimento", t):
        cand += [parse_data(x) for x in re.findall(r"\b\d{2}/\d{2}/\d{4}\b", t[mv.end():mv.end() + 250])]
    cand = [d for d in cand if d]
    venc = max(cand) if cand else None
    if not venc:
        datas = [parse_data(x) for x in re.findall(r"\b\d{2}/\d{2}/\d{4}\b", t)]
        datas = [d for d in datas if d]
        venc = max(datas) if datas else date.today()
    emissor = next((e for e in EMISSORES if re.search(rf"\b{re.escape(e)}\b", t)), None)
    ref = re.search(r"\b(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)\s*/\s*(\d{4})\b", t)
    desc = (emissor.title() if emissor else "Conta") + (f" - conta {ref.group(1)}/{ref.group(2)}" if ref else "")
    return {"data": venc.isoformat(), "descricao": desc, "valor": round(total, 2), "parcela": None}


# ----------------------------------------------------------------- CSV / XLSX
COLS_DATA = ("data", "date", "dt", "data lancamento", "data da compra", "data compra", "data de compra")
COLS_DESC = ("descricao", "title", "estabelecimento", "historico", "lancamento", "description",
             "descricao do lancamento", "memo", "nome", "detalhe", "titulo")
COLS_VALOR = ("valor", "amount", "value", "valor (r$)", "valor r$", "valor em r$", "valor brl", "quantia")


def _achar_coluna(cabecalho, opcoes):
    norm = [_sem_acento(str(c or "")).strip() for c in cabecalho]
    for op in opcoes:
        if op in norm:
            return norm.index(op)
    for i, c in enumerate(norm):
        if any(c.startswith(op) for op in opcoes):
            return i
    return None


def _linhas_para_lancamentos(linhas):
    linhas = [l for l in linhas if any(str(c or "").strip() for c in l)]
    # acha a linha de cabeçalho
    for idx, cab in enumerate(linhas[:15]):
        i_d, i_s, i_v = _achar_coluna(cab, COLS_DATA), _achar_coluna(cab, COLS_DESC), _achar_coluna(cab, COLS_VALOR)
        if i_d is not None and i_v is not None:
            break
    else:
        raise ValueError("Não reconheci as colunas do arquivo. Ele precisa ter colunas de data, descrição e valor.")
    out = []
    for l in linhas[idx + 1:]:
        if len(l) <= max(i_d, i_v):
            continue
        d = l[i_d]
        d = d if isinstance(d, date) else parse_data(str(d))
        v = parse_valor(l[i_v])
        if not d or v is None or v == 0:
            continue
        desc = str(l[i_s]).strip() if i_s is not None and i_s < len(l) else "(sem descrição)"
        if IGNORAR.search(_sem_acento(desc)):
            continue
        out.append({"data": d.isoformat()[:10], "descricao": desc, "valor": v, "parcela": extrair_parcela(desc)})
    return _normalizar_sinal(out)


def _normalizar_sinal(lancs):
    """Extrato bancário: gastos vêm negativos. Fatura de cartão: gastos vêm positivos."""
    if not lancs:
        return lancs
    negativos = sum(1 for l in lancs if l["valor"] < 0)
    if negativos > len(lancs) / 2:
        # é extrato: fica só com as saídas, como gasto positivo
        lancs = [dict(l, valor=round(-l["valor"], 2)) for l in lancs if l["valor"] < 0]
    else:
        lancs = [dict(l, valor=round(l["valor"], 2)) for l in lancs]
    return lancs


def parse_csv(dados: bytes, referencia=None):
    for enc in ("utf-8-sig", "latin-1"):
        try:
            texto = dados.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    amostra = texto[:4000]
    try:
        dialeto = csv.Sniffer().sniff(amostra, delimiters=";,\t|")
        delim = dialeto.delimiter
    except csv.Error:
        delim = ";" if amostra.count(";") > amostra.count(",") else ","
    linhas = list(csv.reader(io.StringIO(texto), delimiter=delim))
    return _linhas_para_lancamentos(linhas), referencia


def parse_xlsx(dados: bytes, referencia=None):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(dados), data_only=True, read_only=True)
    ws = wb.active
    linhas = [list(r) for r in ws.iter_rows(values_only=True)]
    # converte datetimes para date
    for l in linhas:
        for i, c in enumerate(l):
            if hasattr(c, "hour") and hasattr(c, "date"):
                l[i] = c.date()
    return _linhas_para_lancamentos(linhas), referencia


# ----------------------------------------------------------------- OFX
def parse_ofx(dados: bytes, referencia=None):
    texto = dados.decode("latin-1", errors="ignore")
    out = []
    for bloco in re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|</BANKTRANLIST>)", texto, re.S | re.I):
        def campo(nome):
            m = re.search(rf"<{nome}>([^<\r\n]*)", bloco, re.I)
            return m.group(1).strip() if m else ""
        dt = campo("DTPOSTED")[:8]
        v = campo("TRNAMT").replace(",", ".")
        desc = campo("MEMO") or campo("NAME") or "(sem descrição)"
        try:
            d = date(int(dt[:4]), int(dt[4:6]), int(dt[6:8]))
            valor = float(v)
        except ValueError:
            continue
        if IGNORAR.search(_sem_acento(desc)) or valor == 0:
            continue
        out.append({"data": d.isoformat(), "descricao": desc, "valor": valor, "parcela": extrair_parcela(desc)})
    if not out:
        raise ValueError("Não encontrei transações neste OFX.")
    # No OFX, compras quase sempre vêm negativas (cartão e conta)
    return _normalizar_sinal(out), referencia


def ler_documento(nome: str, dados: bytes, referencia=None):
    """Decide se é contracheque (renda) ou fatura/conta/extrato (gastos)."""
    from contracheque import eh_contracheque, parse_contracheque
    if nome.lower().endswith(".pdf"):
        texto = texto_pdf(dados)
        if eh_contracheque(texto):
            return {"tipo": "renda", "renda": parse_contracheque(texto, nome, referencia)}
        lancs, ref = parse_pdf(dados, referencia, texto)
        return {"tipo": "gastos", "lancs": lancs, "ref": ref}
    lancs, ref = ler_arquivo(nome, dados, referencia)
    return {"tipo": "gastos", "lancs": lancs, "ref": ref}


def ler_arquivo(nome: str, dados: bytes, referencia=None):
    ext = nome.lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        return parse_pdf(dados, referencia)
    if ext in ("csv", "txt"):
        return parse_csv(dados, referencia)
    if ext in ("ofx", "qfx"):
        return parse_ofx(dados, referencia)
    if ext in ("xlsx", "xlsm"):
        return parse_xlsx(dados, referencia)
    raise ValueError(f"Formato .{ext} não suportado. Use PDF, CSV, OFX ou XLSX.")
