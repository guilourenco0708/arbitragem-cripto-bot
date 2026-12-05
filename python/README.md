# ArbBot — bot de arbitragem de criptomoedas

Bot assíncrono em Python (ccxt) que procura e executa arbitragem **entre exchanges** e **triangular**,
com gestão de risco, auto-recuperação, base de dados, alertas Telegram e painel de estado.

## O que faz

| Módulo | Função |
|---|---|
| **Cross-exchange** | Compra numa exchange e vende noutra *em simultâneo*, usando inventário que já lá está (sem transferências por trade). Calcula o preço real percorrendo a profundidade do livro de ofertas (VWAP), desconta as taxas de cada exchange e escolhe o tamanho que dá mais lucro. |
| **Triangular** | Dentro de uma exchange: USDT → A → B → USDT. Faz uma triagem rápida a todos os ciclos com os tickers e só confirma os promissores com os livros completos. |
| **Execução** | Ordens limite IOC com margem de slippage. Se uma perna enche só parcialmente, fecha a diferença para ficar neutro. No triangular, se uma perna falha, converte o que ficou de volta à moeda inicial. |
| **Risco** | Perda diária máxima, pausa após N falhas seguidas, livros desatualizados ignorados, reserva mínima de saldo, pausa automática de exchanges com erros, *kill switch* (`touch data/STOP`). |
| **Autogestão** | Supervisor que reinicia o motor com backoff, religa exchanges que caíram, relê a config a cada reinício; Docker/systemd reiniciam o processo; healthcheck HTTP. |
| **Monitorização** | SQLite (oportunidades, trades, saldos, eventos), logs rotativos, alertas Telegram, relatório diário, aviso de inventário desequilibrado, `GET /stats` e `/health`. |

## Começar (modo paper — recomendado durante semanas)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml      # ajuste exchanges, pares e saldos simulados
cp .env.example .env                    # só precisa de chaves para modo live

python main.py scan     # mostra as oportunidades atuais (incluindo as negativas) sem executar
python main.py run      # corre o bot
python main.py report   # estatísticas
curl localhost:8080/stats
```

O modo **paper** usa dados de mercado reais e simula as ordens contra o livro de ofertas real,
com saldos fictícios definidos em `paper_balances`.

### Docker (24/7)
```bash
docker compose up -d --build
docker compose logs -f
```

### systemd (VPS)
Copie o projeto para `/opt/arbbot`, crie o venv e `sudo cp arbbot.service /etc/systemd/system/ && sudo systemctl enable --now arbbot`.

## Passar a modo live

1. Corra em paper tempo suficiente e veja `python main.py report`: se o PnL simulado não é positivo, live também não será.
2. Crie chaves API **só com permissão de trading** — **nunca** com permissão de levantamento — e ative whitelist de IP.
3. Deposite capital nas exchanges: para cross-exchange precisa de **quote (USDT) e base (BTC, ETH…)** em cada uma.
4. Defina `taker_fee` com a sua taxa real (descontos de nível/token mudam tudo).
5. Comece com `max_trade_quote` baixo e `mode: live`.

## Aviso honesto

- **A arbitragem simples é muito competitiva.** Bots profissionais com servidores co-localizados apanham
  os spreads em milissegundos. Com taxas taker normais (0,1% por perna) a maioria das oportunidades
  desaparece; é normal o `scan` mostrar só valores negativos. Taxas baixas (VIP/maker) e pares menos
  líquidos são onde costuma haver margem — com mais risco.
- **O inventário desloca-se**: depois de várias compras na exchange A, fica sem USDT lá. O bot inverte
  o sentido quando o spread o permite e avisa quando está desequilibrado, mas **as transferências entre
  exchanges são manuais de propósito** (automatizá-las exige chaves com permissão de levantamento,
  o que é um risco de segurança sério).
- Riscos reais: latência, pernas parcialmente executadas, exchanges em baixo, mudanças de taxas,
  levantamentos suspensos, risco de contraparte da exchange. **Use apenas dinheiro que pode perder.**
  Isto não é aconselhamento financeiro; confirme as obrigações fiscais no seu país.

## Estrutura
```
main.py                  CLI + supervisor (auto-reinício)
bot/engine.py            ciclo principal, execução, tarefas periódicas, HTTP /stats
bot/exchanges.py         ccxt: livros, taxas, saldos, ordens reais e simuladas
bot/orderbook.py         VWAP pela profundidade do livro
bot/strategies/cross.py  arbitragem entre exchanges
bot/strategies/triangular.py
bot/risk.py  bot/storage.py  bot/notifier.py  bot/config.py
tests/                   testes unitários + ponta-a-ponta offline (pytest)
```
