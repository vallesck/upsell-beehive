# Upsell — Beehive Pix

Página responsiva e backend Python/FastAPI. O valor é fixado no servidor em 2490 centavos. Sem dados pessoais fixos e sem chave secreta no navegador.

## Instalação

1. Instale Python 3.11+ e execute `python -m venv .venv`. Ative o ambiente virtual e rode `pip install -r requirements.txt`.
2. Configure as variáveis de ambiente do servidor conforme `.env.example`. Obtenha a chave em Configurações > Credenciais de API no painel Beehive. Gere `UPSELL_SIGNING_SECRET` com `python -c "import secrets; print(secrets.token_hex(32))"`. Não publique nem envie a chave ao navegador. `PUBLIC_URL` e `SHOP_URL` devem apontar para seus domínios HTTPS. Se usar arquivo `.env`, carregue-o no ambiente de cada processo; o código não lê o arquivo automaticamente.
3. Coloque o vídeo original em `public/video.mp4`. Para mudar a URL do vídeo ou o destino da recusa, edite `CONFIG` em `public/index.html`.
4. Execute `uvicorn app:app --host 127.0.0.1 --port 8000` e publique atrás de um proxy HTTPS. Use armazenamento SQLite persistente, protegido e fora do diretório público; defina `UPSELL_DB` se necessário. Não exponha o comando administrativo na internet.
5. Após a confirmação de um pedido principal na Beehive, gere o link individual com `python app.py link ID_DA_TRANSACAO_PRINCIPAL` (ambiente já configurado). O checkout deve executar o equivalente de `issue_token` apenas no servidor, após verificar que o pedido pertence à sessão do comprador. Redirecione o comprador para a URL resultante. O token é válido por 24 horas. Se o checkout principal for outro gateway, adapte essa validação com a API dele antes de publicar.
6. O botão gera a cobrança sob demanda. A página consulta o status periodicamente; o backend também aceita o webhook documentado e confirma a transação pela API. O comando `python app.py list` lista as cobranças vinculadas. O envio físico conjunto exige integração do seu sistema de pedidos/expedição com os registros pagos (não é feito automaticamente neste pacote).

## Referência e testes

- https://docs.beehivehub.io/api-reference/introduction
- https://docs.beehivehub.io/api-reference/transactions/create-transaction
- https://docs.beehivehub.io/api-reference/transactions/get-transaction
- https://docs.beehivehub.io/api-reference/webhooks/webhook-event

Para executar o teste local: `pip install httpx` e `python -m unittest -v test_app`.
O teste simula as respostas da operadora, incluindo o Pix, o bloqueio de cobrança duplicada e a confirmação via webhook. Nenhum pagamento real é gerado. O código Pix de teste é deliberadamente inválido para pagamento. A documentação pública tipa o campo `pix` como string ou null sem exemplo de Pix não nulo; o código suporta a string EMV e alguns formatos comuns de objeto, mas é necessário validar o retorno real com a operadora.

Caso a criação retorne erro ambíguo/timeout, a cobrança fica em revisão e não é recriada automaticamente. Confira no painel e, se houver cobrança vinculada, use `python app.py recover ID_PRINCIPAL ID_UPSELL` para reconciliar. Não apague registros sem confirmar a situação na operadora. O texto de sorteio está desativado por padrão; só use se a seleção for verdadeira e verificável.


## Deploy na Vercel

O projeto usa o preset FastAPI (vercel.json). O domínio padrão é https://upsellbellamour.vercel.app; se o domínio real mudar, configure PUBLIC_URL.

1. No projeto Vercel, abra Settings > Environment Variables. Configure BEEHIVE_SECRET_KEY (uma chave nova), UPSELL_SIGNING_SECRET (valor aleatório com ao menos 32 caracteres), SHOP_URL (domínio real da loja), PUBLIC_URL (domínio do upsell). Não use prefixos NEXT_PUBLIC_ ou VITE_.
2. Na aba Storage, conecte um banco Postgres pelo Marketplace (Neon, por exemplo). O código reconhece DATABASE_URL ou POSTGRES_URL; use a URL pooled. A tabela é criada automaticamente. Nunca use SQLite em produção na Vercel.
3. Faça redeploy após adicionar variáveis. Consulte /api/health: o diagnóstico consulta a API da Beehive sem criar cobranças.
4. Envie o vídeo autorizado para public/video.mp4 ou configure uma URL HTTPS de vídeo no HTML.
5. No servidor do checkout, após validar que o pedido pago pertence ao comprador atual, execute POST /api/order-link com Authorization: Bearer <UPSELL_SIGNING_SECRET>, Content-Type: application/json e corpo {"transaction_id": ID_DA_TRANSACAO_BEEHIVE}. Redirecione para a URL retornada. Nunca chame este endpoint no navegador ou exponha o segredo. O domínio sem token não confirma pedido nem gera cobrança.
6. Valide o formato retornado pela API e teste o fluxo ponta a ponta antes de liberar aos clientes. Para cobrança real, use apenas dados do comprador daquele pedido. O registro de pagamento não dispara a expedição automaticamente.

A chave pública da Beehive não é usada neste fluxo. Nenhuma credencial real deve ser adicionada ao GitHub.

## Compra direta real

Sem token de pedido, a página abre um formulário com dados reais do comprador e entrega. POST /api/direct-pix cria uma transação de 2490 centavos pela API Beehive. O servidor retorna QR Code somente quando recebe código bancário e consulta o status por token assinado. Não depende de PostgreSQL para compra avulsa; o registro da cobrança fica na operadora. Não há garantia de idempotência entre navegadores/instâncias sem banco persistente; não repetir POST após resposta ambígua. Compra direta não associa outro pedido nem envia automaticamente à expedição. A integração de upsell por pedido assinado continua exigindo banco persistente. SHOP_URL usa o domínio do checkout como fallback até que o domínio da loja seja cadastrado.

## Diagnóstico privado com dados preenchidos uma vez

Execute no seu computador, não no navegador dos clientes. Copie dados_pix.example.json para dados_pix.local.json e preencha somente seus próprios dados para uma compra de teste. O arquivo local é ignorado pelo Git. Não envie esses dados ao repositório.

- python testar_pix.py --conexao : consulta a conexão real com a Beehive, sem cobrança.
- python testar_pix.py --gerar : solicita uma cobrança real de R$ 24,90 após confirmação.
- python testar_pix.py --status : consulta a cobrança criada.

O script utiliza o endpoint de produção da página, as credenciais já instaladas no servidor e o IP da sua conexão. Exibe o código Pix retornado e salva o QR Code localmente quando disponível. Não gera dados fictícios nem repete cobranças automaticamente. O resultado e o QR Code são ignorados pelo Git. Se ocorrer uma falha após confirmar, confira o painel da operadora antes de remover resultado_pix.local.json para outro teste.

O fluxo público continua separado: para não pedir dados novamente aos clientes, utilize os links assinados do pedido principal descritos acima. Não use uma identidade fixa para cobranças de diferentes compradores.

## Teste de rejeição da API, sem formulário

O modo restrito `/?teste=1#TOKEN_DE_ACESSO` mostra um botão de diagnóstico. O token é configurado na Vercel como PIX_TEST_ACCESS, não no GitHub. O endpoint POST /api/test-pix envia uma solicitação deliberadamente inválida para a API real, com o valor real da oferta (2490 centavos) e dados deliberadamente inválidos, e mostra HTTP e mensagens de rejeição. Mantém os textos e a apresentação da oferta. Não gera QR Code fictício nem exibe código pagável. Se a operadora aceitar os dados inválidos, confira a transação no painel e não efetue pagamento. O modo normal de compra permanece separado. Desative o acesso removendo PIX_TEST_ACCESS e fazendo redeploy após concluir o diagnóstico.
