# Meus Gastos

App local para acompanhar gastos a partir das suas faturas. Nada sai do seu computador:
os dados ficam no arquivo `gastos.db`, na mesma pasta.

## Como rodar
1. Instale o Python 3.10+ (python.org — no Windows, marque "Add Python to PATH").
2. Windows: dê dois cliques em `iniciar.bat`. Mac/Linux: rode `./iniciar.sh`.
3. O navegador abre em http://localhost:5050 (a primeira vez demora um pouco para instalar).

## Rodar no Docker
```
docker compose up -d --build
```
Abra http://localhost:5050. O banco fica em `./dados/gastos.db` (sobrevive a atualizações do container).
- Atualizar depois de mudar o código: `docker compose up -d --build`
- Ver logs: `docker compose logs -f`
- Parar: `docker compose down`

Sem compose:
```
docker build -t meus-gastos .
docker run -d --name meus-gastos -p 5050:5050 -v "$(pwd)/dados:/data" meus-gastos
```

> Atenção: o app não tem login. Se publicar num servidor (ex.: Oracle Cloud), não abra a porta 5050
> para a internet. Acesse por túnel SSH (`ssh -L 5050:localhost:5050 usuario@servidor`) ou coloque
> um proxy com senha na frente.

## Como usar
- **Importar:** arraste faturas para qualquer lugar da tela. Aceita PDF (fatura digital), CSV, OFX e XLSX.
  - PDF de fatura: o mês é detectado pela data de vencimento. Se errar, escolha o mês na aba Importar antes de soltar.
  - CSV/OFX de extrato: cada gasto vai para o mês da própria data; entradas (salário, Pix recebido) são ignoradas.
  - Importar o mesmo arquivo de novo não duplica nada.
- **Lançamentos:** troque a categoria de um gasto e o app aprende o estabelecimento para todos os meses.
- **Painel:** total do mês, comparação de cada categoria com a média dos 3 meses anteriores,
  evolução mensal, parcelas futuras e sugestões.
- **Renda & Impacto:** arraste o contracheque (PDF) junto com as faturas; o app reconhece sozinho e lê
  bruto, descontos e líquido. Mostra quanto da renda os gastos comprometem, a regra 50/30/20, quantos dias
  de trabalho cada categoria custa, parcelas futuras sobre a renda, renda × gastos e um simulador de cortes.
  Rendas sem contracheque (freelas, vendas) são lançadas à mão na mesma aba.
- **Orçamentos:** defina limites por categoria e receba alerta ao chegar a 85% e ao estourar.

## Dicas
- Melhor formato: CSV ou OFX exportado pelo app/site do banco (Nubank, Inter, C6, Itaú etc. oferecem).
- Contas avulsas (luz, água, internet) viram 1 lançamento com o total, no mês do vencimento.
- PDF que é só imagem é lido por OCR. No Docker já vem pronto; rodando direto no Windows, instale o Tesseract com idioma português.
- Backup: copie o arquivo `gastos.db`.
- Porta diferente: `set PORTA=6000` (Windows) ou `PORTA=6000 ./iniciar.sh`.
