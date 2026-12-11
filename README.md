# Agenda Corporativa de Recebimento

Aplicação web full-stack para planejamento de recebimentos logísticos, pré-análise de XMLs de NF-e, equalização de carga semanal, gestão de fornecedores e tratativa de pendências de Ordem de Compra (OC).

---

## Principais Funcionalidades

- **Calendário interativo (mês e semana):** visualização com FullCalendar, criação por clique na data/horário, edição, reagendamento por drag-and-drop e bloqueio de conflito de janelas fixas (`07:00` às `19:00`).
- **Pré-análise inteligente de XML (NF-e):** extração automática de CNPJ, razão social, número/série da nota, chave de 44 dígitos, volumes (`qVol`) e Ordem de Compra (`xPed`, `nItemPed` ou observações), agrupando múltiplos fornecedores em lote.
- **Equalização semanal de carga:** meta ideal de **100 notas/dia** e limite operacional de **120 notas/dia**, com sugestão automática do dia útil menos carregado da semana.
- **Fila de Tratativa de OC:** notas fiscais sem OC identificada entram em fila dedicada para regularização (Carta de Correção ou Ordem de Compra), auditoria de recusa/exclusão, reabertura e agendamento por arraste direto no calendário.
- **Perfis e Ranking de Fornecedores:** consolidado histórico por CNPJ, taxa de ocorrências sem OC, tempo médio de resolução e pódio mensal.
- **Consulta gerencial por período e exportações:** KPIs sob demanda por intervalo de datas e downloads em **CSV** (agendamentos, fornecedores, ranking, nivelamento semanal, cobranças de OC e exceções) e **JSON**.
- **Outros tipos de agendamento:** registro de inventários, manutenções, visitas e bloqueios sem impactar a meta diária de notas.

---

## Stack Tecnológica

- **Backend:** Python 3.12, Flask 3.1.1, Waitress 3.0.2
- **Banco de Dados:** SQLite (`database.db` criado automaticamente na inicialização)
- **Frontend:** HTML5, CSS3, JavaScript (Vanilla ES6+) e FullCalendar 6.1.18
- **Testes:** `unittest` (stdlib) + `app.test_client()`

---

## Estrutura do Projeto

```text
agendamento_log/
├── app.py                   # Aplicação Flask, regras de negócio, SQLite e rotas REST/CSV
├── start_server.py          # Inicialização em produção com Waitress
├── seed_demo.py             # Script opcional para popular dados fictícios de demonstração
├── requirements.txt         # Dependências Python
├── .env.example             # Modelo de variáveis de ambiente
├── Dockerfile               # Empacotamento em container (usuário não-root)
├── examples/                # XMLs fictícios de NF-e (com OC e sem OC) para teste imediato
├── static/
│   ├── css/style.css
│   └── js/app.js
├── templates/
│   └── index.html
├── tests/
│   └── test_app.py          # Testes automatizados dos fluxos principais
└── uploads/                 # Pasta local para anexos (ignorada no Git)
```

---

## Como Executar Localmente

### 1. Clonar e criar ambiente virtual

**Windows (PowerShell):**
```powershell
git clone https://github.com/GasparJV5/agendamento_log.git
cd agendamento_log
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / macOS:**
```bash
git clone https://github.com/GasparJV5/agendamento_log.git
cd agendamento_log
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. (Opcional) Configurar variáveis de ambiente

Copie `.env.example` para `.env` caso queira definir `PORT`, `SECRET_KEY` ou caminhos personalizados:

```powershell
Copy-Item .env.example .env
```

### 3. (Opcional) Popular dados fictícios de demonstração

Para visualizar o calendário, os gráficos de carga semanal, o ranking de fornecedores e a fila de OC já preenchidos com dados fictícios:

```bash
python seed_demo.py
```

*(Para limpar e recriar a base demo a qualquer momento, use `python seed_demo.py --reset`.)*

### 4. Subir a aplicação

- **Modo desenvolvimento (Flask):**
  ```bash
  python app.py
  ```
- **Modo produção (Waitress):**
  ```bash
  python start_server.py
  ```

Acesse no navegador: **http://127.0.0.1:5050** (ou **http://localhost:5050**).

---

## Como Testar o Upload de XML na Prática

A pasta `examples/` contém dois XMLs de NF-e **100% fictícios** prontos para testar os dois fluxos principais no botão **+ Novo agendamento**:

1. `examples/nfe_demo_com_oc.xml` — simula uma NF-e com `xPed` (`OC-2026-0412`) e `18` volumes, liberando o agendamento direto.
2. `examples/nfe_demo_sem_oc.xml` — simula uma NF-e sem Ordem de Compra, enviando a nota automaticamente para a fila de **Cobrança de OC** para você tratar e depois agendar.

---

## Testes Automatizados

Execute a suíte de testes (usa um diretório temporário isolado, sem alterar seu `database.db`):

```bash
python -m unittest discover -s tests -v
```

---

## Execução com Docker

```bash
docker build -t agendamento-log .
docker run --rm -p 5050:5050 agendamento-log
```

---

## Principais Endpoints

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/` | Interface web principal |
| `GET` | `/health` | Healthcheck da aplicação e banco SQLite |
| `GET` / `POST` | `/api/agendamentos` | Lista eventos no calendário e cria agendamentos |
| `PUT` / `DELETE` | `/api/agendamentos/<id>` | Atualiza ou exclui agendamento e anexos |
| `PATCH` | `/api/agendamentos/<id>/reagendar` | Reagenda data/horário via drag-and-drop |
| `POST` | `/api/xml/pre-analise` | Faz parsing em lote dos XMLs e detecta pendências de OC |
| `GET` | `/api/indicadores` | Carga semanal, ocupação por horário e totais do mês |
| `GET` | `/api/consulta-painel` | Indicadores gerenciais sob consulta (`inicio`, `fim`) |
| `GET` | `/api/fornecedores` / `/api/fornecedores/<id>` | Perfis e qualidade documental por fornecedor |
| `GET` / `PATCH` / `POST` | `/api/tratativas-oc*` | Fluxo completo de tratativa e agendamento de OC |
| `GET` | `/relatorio.*.csv` e `/relatorio.json` | Exportação de relatórios operacionais e gerenciais |
