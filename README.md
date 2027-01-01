# LotoLab · Minhas apostas

Aplicação privada para registrar apostas simples de **15 dezenas da Lotofácil**,
acompanhar gastos, conferir acertos e registrar recebimentos. Interface em português,
responsiva para computador e celular. Sem compra automática, pagamentos ou estatística
preditiva nesta entrega.

## Executar localmente

Requisitos: Python 3.12+ e [uv](https://docs.astral.sh/uv/).

```bash
cd /home/michael/lotolab
uv sync --locked
uv run python -m lotolab setup-local
uv run --env-file .env uvicorn lotolab.web:create_app --factory --host 127.0.0.1 --port 8000
```

Abra **http://127.0.0.1:8000** e entre com a senha escolhida no setup (mínimo de 12
caracteres). O setup solicita a senha sem exibi-la e grava somente seu hash. Não
sobrescreve um `.env` existente. No próximo início, execute apenas o último comando.

O modo local usa cookie HTTP e escuta somente no próprio computador. Para acessar
pelo celular fora dele, configure publicação HTTPS e domínio conforme a seção abaixo.
Não basta abrir a porta da aplicação na internet.

## Fluxo de uso

1. Defina o limite do mês em **Resumo do mês → Definir limite**.
2. Adicione concurso e 15 dezenas distintas entre 01 e 25. O jogo fica em rascunho.
3. Após a compra manual na Caixa, abra o jogo e confirme valor e data do recibo.
4. Anexe um comprovante PDF, PNG ou JPEG, com até 5 MiB.
5. Em **Resultados**, importe um TXT/JSON ou cadastre as dezenas e os prêmios por aposta simples. A aplicação confere todas as apostas confirmadas daquele concurso.
6. Se ganhar e receber, registre a data do recebimento na página da aposta.
7. Consulte o resumo mensal e exporte os registros em CSV.

### Regras financeiras

- O limite é consumido no mês da **data da compra**, no calendário de São Paulo.
  Cada confirmação verifica o orçamento dentro da mesma transação de escrita.
- Rascunhos não consomem limite. Um prêmio não amplia o teto. O sistema controla
  registros e não consegue impedir apostas realizadas fora dele.
- O resumo de gastos e prêmios agrupa apostas pelo mês da compra. O caixa agrupa
  recebimentos pela data de recebimento. Ambos aparecem identificados separadamente.
- Prêmios ainda não informados são **pendentes**, não zero. Resultado e ROI permanecem
  parciais enquanto há apostas pendentes. ROI sem gasto aparece como indefinido.
- Custos e prêmios são armazenados em centavos inteiros. O custo é o efetivamente
  pago, sem presumir o preço atual ou reescrever o histórico.
- O jogo duplicado no mesmo concurso exige confirmação explícita: uma duplicação
  efetivamente comprada precisa entrar nos gastos.
- Para corrigir um cadastro antes da apuração, cancele com justificativa e registre
  outro. Cancelamentos ficam auditados; não servem para apagar perdas reais.
- Apostas apuradas não podem ser canceladas nesta versão. Correções financeiras
  excepcionais após apuração não têm editor na interface; exigem evolução auditável
  do módulo, sem edição direta no banco.

### Resultados e conferência

A tela **Resultados** permite importar arquivo TXT ou JSON, colar texto, consultar
um concurso na Caixa e cadastrar/revisar um resultado manualmente. O histórico tem
busca por concurso e paginação de 50 registros.

### Importação do histórico

O TXT aceita uma linha por concurso, no formato:

```text
Concurso: 1 | Data: 29/09/2003 | Números: 02 03 05 06 09 10 11 13 14 16 18 20 23 24 25
```

O importador valida o arquivo inteiro antes de preparar a prévia: datas, intervalo,
quantidade e unicidade das dezenas, identificação do concurso e duplicatas divergentes.
Aceita UTF-8 (com ou sem BOM) e Windows-1252, até 5 MiB e 10.000 concursos. Ordena
por número e informa lacunas, duplicatas idênticas, datas repetidas ou regressivas.
Esses alertas descrevem o arquivo, sem afirmar que a fonte já foi reconciliada.

Antes da confirmação, a prévia mostra novos concursos, premiações a completar,
registros iguais e divergências. A confirmação reavalia a base dentro de uma única
transação. O arquivo bruto, seu hash, origem e relatório ficam preservados no banco
para auditoria e backup. A prévia expira em 24 horas; reenviar o arquivo é permitido.

- Novos concursos são inseridos e suas apostas confirmadas são conferidas.
- Registros iguais não duplicam concursos nem geram revisões desnecessárias.
- TXT sem premiação nunca apaga os prêmios existentes. Prêmios ausentes ficam pendentes.
- JSON pode completar faixas ainda desconhecidas, com conferência automática.
- Data, dezenas ou prêmios divergentes dos existentes são **ignorados e relatados**;
  os outros registros válidos são processados. Revisões exigem o fluxo manual com motivo.
- Confirmar a mesma importação novamente retorna o relatório anterior sem reaplicar.

O JSON aceita o objeto de resultado da API da Caixa ou uma lista desses objetos.
Campos principais: `tipoJogo`, `numero`, `dataApuracao`, `listaDezenas` e
`listaRateioPremio`. Faixas e descrições são validadas; valores são convertidos em
centavos sem passar por ponto flutuante binário.

### Consulta direta à Caixa

Fonte do portal: https://loterias.caixa.gov.br/Paginas/Lotofacil.aspx

Endpoint investigado: `https://servicebus2.caixa.gov.br/portaldeloterias/api/lotofacil`;
acrescente `/NUMERO` para consultar um concurso específico. A consulta é sob demanda,
com timeout, limite de resposta e intervalo entre chamadas pela interface. Os dados
retornados passam pela mesma prévia antes da gravação.

**No teste na VPS em 01/01/2027, a consulta recebeu HTTP 403.** O servidor trata essa
falha sem alterar resultados. A estrutura JSON do concurso 1 foi verificada por outra
ferramenta de consulta web, mas isso não demonstra disponibilidade da API na VPS.
Não há agendamento automático ativo nem garantia de estabilidade ou SLA dessa interface.
Pode-se importar o JSON baixado pelo usuário quando o acesso estiver disponível.

CLI para importação ou futura integração com agendador:

```bash
# Sem --apply, valida e cria apenas uma prévia.
uv run --env-file .env python -m lotolab import-results historico.txt --source "Histórico fornecido"
uv run --env-file .env python -m lotolab import-results historico.txt --source "Histórico fornecido" --apply
uv run --env-file .env python -m lotolab fetch-caixa --contest 1
```

Não agende consultas enquanto a conectividade oficial não estiver validada. O comando
`fetch-caixa` também aceita `--apply`; sem `--contest`, busca o concurso mais recente.
Ele não percorre todo o histórico nem resolve automaticamente lacunas antigas.

### Cadastro manual e revisões

Informe cada faixa com o valor por aposta simples daquele concurso. Não use uma
premiação atual para preencher um concurso antigo. Campo vazio significa pendente;
zero é um valor conhecido. Apostas com menos de 11 acertos têm prêmio zero.

Revisar manualmente exige justificativa e preenchimento de todos os campos novamente.
Cada versão é auditada e as apostas são recalculadas. O valor já recebido é preservado;
se divergir do novo prêmio, a página da aposta exibe o alerta. Dados de arquivo e dados
transcritos não têm certificação independente de origem: confira a fonte oficial.

## Estrutura e decisões técnicas

- FastAPI, Jinja2 e CSS local, sem dependência de serviços externos na navegação.
- SQLite em modo WAL, esquema 2 (tabela de importações adicionada sem remover dados do esquema 1), transações `BEGIN IMMEDIATE`.
- Uma conta privada nesta entrega. Permissões por participante e cotas familiares
  ficam para uma fase posterior; não use a conta compartilhada para isolamento familiar.
- Sessão assinada com expiração de 8 horas; senha PBKDF2, CSRF, limite de corpo,
  cookies HttpOnly e proteção contra tentativas repetidas de login.
- Comprovantes fora do diretório público, com nomes aleatórios; download exige login.
- Auditoria de criação, confirmação, cancelamento, limites, resultados e recebimentos.
- Páginas renderizadas no servidor para concluir o fluxo com menor complexidade.
  A interface React do plano original foi adiada; o domínio está separado da web.
- Acesso SQLite direto nesta entrega; mudanças futuras do esquema devem introduzir
  migrações explícitas antes de alterar dados existentes.

## Testes

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Os testes cobrem apuração por faixa, confirmação concorrente no orçamento, duplicação,
revisões, diferenças entre recebido e apurado, autenticação, CSRF, upload, exportação
CSV, importação idempotente e restauração. Os testes não consultam a Caixa e não usam dados reais.

## Backup e restauração

```bash
uv run --env-file .env python -m lotolab backup --destination ./backups
uv run python -m lotolab restore ./backups/PASTA_GERADA ./dados-restaurados
```

O backup usa a API de snapshot do SQLite e copia os comprovantes sob bloqueio de
escrita. Não copie apenas o arquivo SQLite enquanto a aplicação grava em WAL.
A restauração verifica a integridade e exige destino novo, sem sobrescrever arquivos.
Para usar a cópia restaurada, pare o serviço, ajuste `LOTOLAB_DATA_DIR` e reinicie.
Preserve `.env` de forma segura separadamente; ele não está incluído no backup.

Agende diariamente e mantenha cópia criptografada fora da VPS, com acesso restrito.
O comando local não envia dados para armazenamento externo. Os exemplos de timer
estão em `deploy/`; ajustar caminhos e instalar são passos de publicação.

## Publicação na VPS

Exemplos em `deploy/lotolab.service`, `deploy/nginx.conf` e `deploy/lotolab-backup.*`.
Eles **não foram instalados**. Antes de ativar:

- Instale a aplicação em `/opt/lotolab`, com usuário de serviço `lotolab`, e crie
  `/var/lib/lotolab`, `/var/backups/lotolab` e `/etc/lotolab` com acesso restrito.
- Execute `uv sync --locked --no-dev` no diretório da aplicação.
- Em `/etc/lotolab/lotolab.env`, configure `LOTOLAB_SECRET`, `LOTOLAB_PASSWORD_HASH`,
  `LOTOLAB_DATA_DIR=/var/lib/lotolab`, `LOTOLAB_INSECURE_COOKIE=false` e
  `LOTOLAB_HOSTS=seu-dominio`. Gere chave e hash conforme `.env.example`.
- Ajuste o domínio e os certificados no Nginx e teste a configuração.
- Use um worker nesta versão, respeitando o controle de tentativas de login em memória.
- Ative serviço e timer; confirme `/health`, login, upload, backup e restauração.

Dados, senhas, `.env`, backups e anexos locais são ignorados pelo Git.
O plano estatístico e o agendamento de coleta oficial ficam para a próxima etapa.
