# Agenda Corporativa de Recebimento

Aplicação Flask + SQLite para agendamento de notas, calendário, anexos XML/OC, indicadores, equalização semanal e relatório CSV.

## Executar no Windows

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py app.py
```

Abra `http://127.0.0.1:5000`.

Para uso em rede local:

```powershell
py start_server.py
```

Acesse pelo IP do computador servidor na porta 5000. Configure o Firewall do Windows e use HTTPS/autenticação antes de uso produtivo.
