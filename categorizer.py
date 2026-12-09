"""Categorização automática de lançamentos por palavras-chave + regras aprendidas."""
import re
import unicodedata

CATEGORIAS = [
    "Mercado", "Restaurantes e Delivery", "Transporte", "Combustível", "Saúde",
    "Assinaturas e Streaming", "Compras Online", "Vestuário", "Casa e Contas",
    "Educação", "Lazer e Viagem", "Veículo", "Beleza e Cuidados", "Pets", "Serviços Financeiros",
    "Impostos e Taxas", "Outros",
]

# Palavras-chave (já sem acento, minúsculas). A ordem importa: a primeira que bater vence.
REGRAS_PADRAO = [
    ("Restaurantes e Delivery", ["ifood", "ifd*", "ifd ", "rappi", "ze delivery", "aiqfome", "restaurante", "lanchonete",
        "pizzaria", "pizza", "burger", "mcdonald", "mc donald", "bk ", "burger king", "subway", "habib",
        "outback", "padaria", "panificadora", "cafe", "cafeteria", "starbucks", "bar ", "churrascaria",
        "sushi", "acai", "sorveteria", "doceria", "bistro", "giraffas", "spoleto", "lanches", "boteco"]),
    ("Assinaturas e Streaming", ["netflix", "spotify", "amazon prime", "amazonprime", "prime video", "hostinger", "assinet", "locaweb", "registro.br", "primevideo",
        "disney", "hbo", "max.com", "globoplay", "youtube", "google one", "icloud", "apple.com",
        "deezer", "paramount", "crunchyroll", "chatgpt", "openai", "claude", "anthropic", "microsoft",
        "adobe", "canva", "dropbox", "assinatura", "smartfit", "smart fit", "bluefit", "academia",
        "gympass", "wellhub", "totalpass", "kindle"]),
    ("Compras Online", ["mercadolivre", "mercado livre", "mercadopago", "amazon", "shopee", "aliexpress",
        "magalu", "magazine luiza", "americanas", "submarino", "casas bahia", "kabum", "shein", "temu",
        "pichau", "terabyte", "netshoes"]),
    ("Mercado", ["supermercado", "mercado", "atacadao", "assai", "carrefour", "pao de acucar", "extra ",
        "guanabara", "prezunic", "mundial", "hortifruti", "sams club", "makro", "dia ", "zona sul",
        "superm", "atacarejo", "sacolao", "acougue", "mercearia", "costazul", "supermarket"]),
    ("Transporte", ["uber", "99app", "99 pop", "99pop", "cabify", "metro", "metrorio", "supervia",
        "bilhete unico", "riocard", "onibus", "estacionamento", "estapar", "sem parar", "conectcar",
        "veloe", "nutag", "pedagio", "taxi", "brt"]),
    ("Combustível", ["posto", "shell", "ipiranga", "petrobras", "br mania", "combustivel", "auto posto", "ale "]),
    ("Saúde", ["farmacia", "drogaria", "drogasil", "raia", "pacheco", "pague menos", "venancio",
        "hospital", "clinica", "laboratorio", "lab ", "unimed", "amil", "sulamerica saude", "odonto",
        "dentista", "medic", "exame", "consulta", "hapvida", "bradesco saude"]),
    ("Vestuário", ["renner", "riachuelo", "c&a", "cea ", "zara", "hering", "marisa", "centauro",
        "decathlon", "nike", "adidas", "calcados", "roupas", "moda", "pernambucanas"]),
    ("Casa e Contas", ["light", "enel", "cedae", "aguas", "sabesp", "comgas", "naturgy", "claro",
        "vivo", "tim ", "oi ", "nio fibra", "fibra", "net virtua", "internet", "telefone", "recarga de celular", "recarga", "condominio", "aluguel",
        "leroy", "telhanorte", "c&c", "tok stok", "tokstok", "mobly", "camicado", "home center"]),
    ("Educação", ["escola", "colegio", "faculdade", "universidade", "curso", "udemy", "alura",
        "hotmart", "livraria", "papelaria", "kalunga", "saraiva", "estante virtual", "material escolar"]),
    ("Lazer e Viagem", ["cinema", "cinemark", "kinoplex", "ingresso", "sympla", "eventim", "teatro",
        "show", "hotel", "pousada", "airbnb", "booking", "decolar", "latam", "gol linhas", "azul linhas",
        "azul ", "123milhas", "parque", "steam", "playstation", "xbox", "nintendo", "epic games"]),
    ("Beleza e Cuidados", ["salao", "barbearia", "barber", "cabeleireiro", "estetica", "boticario",
        "natura", "sephora", "avon", "manicure", "perfumaria", "eudora"]),
    ("Pets", ["petz", "cobasi", "petshop", "pet shop", "veterinari", "racao", "petlove"]),
    ("Veículo", ["tokio marine", "porto seguro", "mapfre", "azul seguros", "allianz", "hdi seguros",
        "seguro auto", "oficina", "auto pecas", "autopecas", "lava jato", "webmotors", "olx autos"]),
    ("Serviços Financeiros", ["anuidade", "seguro", "iof", "juros", "encargo", "multa", "tarifa",
        "rotativo", "parcelamento de fatura"]),
    ("Impostos e Taxas", ["ipva", "iptu", "detran", "dare", "darf", "licenciamento", "receita federal"]),
]


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    t = t.lower()
    t = re.sub(r"\s+", " ", t)
    return f" {t.strip()} "


def chave_estabelecimento(descricao: str) -> str:
    """Reduz a descrição a uma chave estável para aprender regras (tira parcelas, números, cidade)."""
    t = normalizar(descricao)
    t = re.sub(r"\b\d{1,2}\s*/\s*\d{1,2}\b", " ", t)      # parcela 03/10
    t = re.sub(r"parc(ela)?\s*\d+\s*(de)?\s*\d*", " ", t)
    t = re.sub(r"[*#\-_.]", " ", t)
    t = re.sub(r"\d+", " ", t)
    palavras = [p for p in t.split() if len(p) > 1][:3]
    return " ".join(palavras)


def categorizar(descricao: str, regras_usuario: dict | None = None) -> str:
    regras_usuario = regras_usuario or {}
    chave = chave_estabelecimento(descricao)
    if chave and chave in regras_usuario:
        return regras_usuario[chave]
    t = normalizar(descricao)
    for categoria, palavras in REGRAS_PADRAO:
        for p in palavras:
            if p in t:
                return categoria
    return "Outros"
