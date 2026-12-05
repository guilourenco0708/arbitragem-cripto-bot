# Copy-index Hyperliquid

Bot que segue os **melhores traders da Hyperliquid** e replica o que eles têm em comum.

## Como decide

1. **Escolhe os traders** da leaderboard pública. Filtros:
   - capital de pelo menos 50 000 $;
   - ROI a 30 dias entre +5% e +300%;
   - mais de 1 M$ de volume no mês;
   - lucro total positivo.

   Depois pontua cada um pela posição relativa em ROI mensal, ROI total, ROI semanal, tamanho e consistência, e fica com os 10 melhores. Volta a escolher a cada 12 h.
2. **Lê as posições** de cada trader e converte-as em exposição face ao capital dele. Por exemplo, um long de 2 M$ numa conta de 1 M$ conta como +2x.
3. **Constrói o índice**: faz a média ponderada das exposições e só mantém as moedas em que pelo menos 2 traders estão no mesmo sentido. Aplica limites por moeda e no total.
4. **Ajusta a tua carteira** para o índice a cada 60 s. Só mexe quando a diferença é relevante (mais de 15% da posição e mais de 12 $), para não gastar em taxas.
5. **Proteções**:
   - fecha tudo e pára se o capital cair 15% desde o máximo, ou se atingir a perda diária máxima;
   - pára de imediato se existir o ficheiro `data/STOP` (*kill switch*);
   - ignora traders com mais de 25x de alavancagem.

## Usar

```bash
pip install -r requirements.txt
cp config.example.yaml config.yaml
cp .env.example .env

python main.py leaders   # quem seria seguido agora
python main.py index     # o que o bot compraria agora (não opera)
python main.py run       # modo paper (simulado) por defeito
python main.py report    # resumo
docker compose up -d     # 24/7 num servidor
```

## Modo live (dinheiro real)

1. Em **app.hyperliquid.xyz → API**, cria uma **API wallet** (*agent*). Essa chave pode abrir e fechar posições, mas **não pode levantar fundos**. Nunca uses a chave privada da tua carteira principal.
2. Põe no `.env`:
   - `HL_ACCOUNT_ADDRESS`: o endereço da tua conta;
   - `HL_AGENT_PRIVATE_KEY`: a chave da API wallet.
3. No `config.yaml`, muda para `mode: live` e começa com pouco capital.

## Riscos

Copiar traders não garante lucro:

- o desempenho passado não se repete;
- entras depois deles, a preço pior;
- pagas taxas e funding;
- em mercados rápidos as perdas acumulam-se antes do próximo ajuste.

Corre em paper durante semanas antes de pensares em live. Isto não é aconselhamento financeiro.
