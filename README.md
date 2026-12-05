# Arbitragem cripto

Dois projetos no mesmo repositório:

| Pasta | O que é | Para quê |
|---|---|---|
| [`web/`](web/) | **Radar de arbitragem**: uma página HTML única que se liga em tempo real à Binance, OKX, Bybit, Kraken e Coinbase | Ver oportunidades e testar a estratégia com uma carteira **simulada**, sem instalar nada |
| [`python/`](python/) | **ArbBot**: bot em Python (ccxt) para correr 24/7 num servidor, com Docker e systemd | Operar a sério (modo `live`) depois de a simulação dar bons resultados |

## Radar no navegador (`web/index.html`)

Abre em **https://guilourenco0708.github.io/arbitragem-cripto-bot/**, ou descarrega o ficheiro e abre-o com duplo clique. Inclui:

- escada de preços e matriz de todas as rotas compra × venda
- arbitragem triangular na Binance, com os ciclos descobertos automaticamente
- um bot que decide sozinho e explica cada decisão: confirmações seguidas, filtro de volatilidade e de dados suspeitos, aprendizagem por rota, gestão de inventário, perda máxima e pausas
- perfis Prudente, Equilibrado e Agressivo, histórico e exportação para CSV

A página só simula e só funciona enquanto estiver aberta.

## Bot em Python (`python/`)

```bash
cd python
pip install -r requirements.txt
cp config.example.yaml config.yaml
python main.py scan    # ver oportunidades
python main.py run     # modo paper (simulado) por defeito
```

Consulta [`python/README.md`](python/README.md) para Docker, systemd, modo live e segurança das chaves API.

## Aviso

A arbitragem simples é muito competitiva e as taxas comem a maior parte das diferenças de preço. Testa primeiro em simulação, usa chaves API **sem permissão de levantamento** e só arrisca dinheiro que possas perder. Isto não é aconselhamento financeiro.
