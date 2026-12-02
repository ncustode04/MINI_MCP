import unittest
import ssl
from unittest.mock import Mock, patch

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from servidor_mcp import _pedir_csv_ine, consultar_mortalidad_ine


CSV_PRUEBA = """Causa de muerte;Sexo;Edad;Periodo;Total
001-102 Tumores;Total;Todas las edades;2024;100
001-102 Tumores;Total;Todas las edades;2025;110
009-041 Enfermedades del sistema circulatorio;Total;Todas las edades;2025;120
"""


class ConsultarMortalidadIneTests(unittest.TestCase):
    @patch("servidor_mcp._pedir_csv_ine", return_value=CSV_PRUEBA)
    def test_filtra_solo_el_ano_solicitado(self, _pedir_csv):
        resultado = consultar_mortalidad_ine(year=2025)

        self.assertEqual([2025, 2025], [fila["year"] for fila in resultado["observaciones"]])

    @patch("servidor_mcp._pedir_csv_ine", return_value=CSV_PRUEBA)
    def test_sin_ano_conserva_todos_los_anos(self, _pedir_csv):
        resultado = consultar_mortalidad_ine()

        self.assertEqual([2024, 2025, 2025], [fila["year"] for fila in resultado["observaciones"]])

    @patch("servidor_mcp.httpx.get", side_effect=httpx.ConnectTimeout("tiempo agotado"))
    def test_registra_causa_tecnica_y_conserva_mensaje_publico(self, _get):
        with self.assertLogs("uvicorn.error", level="WARNING") as capturado:
            with self.assertRaisesRegex(ToolError, "El INE no responde"):
                _pedir_csv_ine()

        self.assertIn("ConnectTimeout", capturado.output[0])
        self.assertIn("tiempo agotado", capturado.output[0])

    @patch("servidor_mcp.httpx.get")
    def test_descarga_usa_tls_del_sistema_sin_desactivar_verificacion(self, get):
        get.return_value = Mock(status_code=200, content=b"csv")

        self.assertEqual("csv", _pedir_csv_ine())

        contexto = get.call_args.kwargs["verify"]
        self.assertIsInstance(contexto, ssl.SSLContext)
        self.assertEqual(ssl.CERT_REQUIRED, contexto.verify_mode)
        self.assertTrue(contexto.check_hostname)
        subjects = [str(cert["subject"]) for cert in contexto.get_ca_certs()]
        self.assertTrue(any("AC Componentes Informáticos" in subject for subject in subjects))


if __name__ == "__main__":
    unittest.main()
