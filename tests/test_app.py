"""Testes automatizados para os principais fluxos da Agenda Corporativa de Recebimento."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

_TEMP_DIR = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_TEMP_DIR.name) / "test.db")
os.environ["UPLOAD_FOLDER"] = str(Path(_TEMP_DIR.name) / "uploads")

import app as agenda_app  # noqa: E402


EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def next_weekday(offset_days: int = 1) -> date:
    """Retorna o próximo dia útil a partir de hoje."""
    candidate = date.today() + timedelta(days=offset_days)
    while candidate.weekday() > 4:
        candidate += timedelta(days=1)
    return candidate


class AgendamentoAppTestCase(unittest.TestCase):
    """Testes funcionais das rotas e regras de negócio em banco isolado."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        agenda_app.DATABASE = Path(self.temp_dir.name) / "test.db"
        upload_dir = Path(self.temp_dir.name) / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        agenda_app.UPLOAD_FOLDER = upload_dir
        agenda_app.app.config["UPLOAD_FOLDER"] = str(upload_dir)
        agenda_app.app.config["TESTING"] = True
        agenda_app.init_db()
        self.client = agenda_app.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_index_and_health(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json()["status"], "ok")

    def test_manual_appointment_conflict_and_capacity(self) -> None:
        target = next_weekday(1).isoformat()
        res = self.client.post(
            "/api/agendamentos",
            data={
                "data_agendada": target,
                "horario_inicio": "08:00",
                "tipo_agendamento": "notas",
                "fornecedor": "Fornecedor Teste Ltda",
                "quantidade_notas": "2",
                "numero_nota[]": ["NF-100", "NF-101"],
                "volumes_nota[]": ["10", "5"],
            },
        )
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.get_json()["ok"])

        conflict = self.client.post(
            "/api/agendamentos",
            data={
                "data_agendada": target,
                "horario_inicio": "08:00",
                "tipo_agendamento": "notas",
                "fornecedor": "Outro Fornecedor",
                "quantidade_notas": "1",
                "numero_nota[]": ["NF-200"],
                "volumes_nota[]": ["3"],
            },
        )
        self.assertEqual(conflict.status_code, 400)
        self.assertIn("Conflito", conflict.get_json()["mensagem"])

        over_limit = self.client.post(
            "/api/agendamentos",
            data={
                "data_agendada": target,
                "horario_inicio": "09:00",
                "tipo_agendamento": "notas",
                "fornecedor": "Fornecedor Grande",
                "quantidade_notas": "119",
                "numero_nota[]": [f"N-{i}" for i in range(119)],
                "volumes_nota[]": ["1" for _ in range(119)],
            },
        )
        self.assertEqual(over_limit.status_code, 400)
        self.assertIn("acima do limite", over_limit.get_json()["mensagem"])

    def test_xml_preview_and_oc_treatment_flow(self) -> None:
        xml_sem_oc = EXAMPLES_DIR / "nfe_demo_sem_oc.xml"
        with xml_sem_oc.open("rb") as fp:
            preview = self.client.post(
                "/api/xml/pre-analise",
                data={"xml": (fp, xml_sem_oc.name)},
                content_type="multipart/form-data",
            )
        self.assertEqual(preview.status_code, 200)
        payload = preview.get_json()
        self.assertEqual(payload["total_notas"], 1)
        self.assertFalse(payload["grupos"][0]["notas"][0]["tem_oc"])

        treatments = self.client.get("/api/tratativas-oc").get_json()
        self.assertEqual(len(treatments), 1)
        treatment_id = treatments[0]["id"]

        treat = self.client.patch(
            f"/api/tratativas-oc/{treatment_id}",
            json={
                "solucao_tipo": "ordem_compra",
                "solucao_detalhe": "OC-2026-9999 liberada",
                "responsavel": "Analista Demo",
            },
        )
        self.assertEqual(treat.status_code, 200)

        target = next_weekday(2).isoformat()
        schedule = self.client.post(
            f"/api/tratativas-oc/{treatment_id}/agendar",
            json={"data_agendada": target, "horario_inicio": "10:00", "observacao": "Agendado via teste"},
        )
        self.assertEqual(schedule.status_code, 201)

        csv_collections = self.client.get("/relatorio.cobrancas.csv")
        self.assertEqual(csv_collections.status_code, 200)
        self.assertIn("SUPRIMENTOS ATLANTICO DEMO S.A.", csv_collections.get_data(as_text=True))

    def test_xml_with_oc_duplicate_check_and_reports(self) -> None:
        target = next_weekday(3).isoformat()
        xml_com_oc = EXAMPLES_DIR / "nfe_demo_com_oc.xml"
        with xml_com_oc.open("rb") as fp:
            created = self.client.post(
                "/api/agendamentos",
                data={
                    "data_agendada": target,
                    "horario_inicio": "11:00",
                    "tipo_agendamento": "notas",
                    "fornecedor": "DISTRIBUIDORA HORIZONTE DEMO LTDA",
                    "quantidade_notas": "1",
                    "xml": (fp, xml_com_oc.name),
                },
                content_type="multipart/form-data",
            )
        self.assertEqual(created.status_code, 201)

        dup = self.client.get("/api/validar-duplicidade?chave=35261211222333000181550010000104511000010451")
        self.assertEqual(dup.status_code, 200)
        self.assertTrue(dup.get_json()["duplicado"])

        dashboard = self.client.get(f"/api/consulta-painel?inicio={target}&fim={target}")
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.get_json()["indicadores"]["notas"], 1)

        bad_date = self.client.get("/api/consulta-painel?inicio=data-invalida&fim=2026-12-10")
        self.assertEqual(bad_date.status_code, 400)
        self.assertFalse(bad_date.get_json()["ok"])

        report_json = self.client.get(f"/relatorio.json?inicio={target}&fim={target}")
        self.assertEqual(report_json.status_code, 200)
        self.assertEqual(report_json.get_json()["total_agendamentos"], 1)

        report_csv = self.client.get(f"/relatorio.agendamentos.csv?inicio={target}&fim={target}")
        self.assertEqual(report_csv.status_code, 200)
        self.assertIn("DISTRIBUIDORA HORIZONTE DEMO LTDA", report_csv.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
