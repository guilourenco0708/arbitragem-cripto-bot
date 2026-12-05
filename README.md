# Bots cripto

| Pasta | O que é |
|---|---|
| [`hyperliquid-bot/`](hyperliquid-bot/) | **Copy-index Hyperliquid**: bot em Python que segue o consenso dos melhores traders da leaderboard da Hyperliquid (paper e live) |
| [`web/index.html`](web/index.html) | **Dashboard do copy-index** no navegador: escolhe os traders, mostra o índice e simula a carteira em tempo real |
| [`arbitragem-python/`](arbitragem-python/) | Bot antigo de arbitragem entre exchanges e triangular (ccxt) |
| [`web/arbitragem.html`](web/arbitragem.html) | Radar antigo de arbitragem no navegador |

Os dashboards ficam publicados em **https://guilourenco0708.github.io/arbitragem-cripto-bot/** quando o GitHub Pages está ativo. O radar de arbitragem fica no mesmo endereço, em `/arbitragem.html`.

## Começar

```bash
cd hyperliquid-bot
pip install -r requirements.txt
cp config.example.yaml config.yaml
python main.py index    # ver o que o bot faria agora
python main.py run      # simulação
```

Para usar dinheiro real e conhecer os riscos, lê o [`hyperliquid-bot/README.md`](hyperliquid-bot/README.md). Isto não é aconselhamento financeiro.
