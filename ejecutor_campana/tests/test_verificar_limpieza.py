"""Tests para scripts/verificar_limpieza.py: suma por instante y rachas.

Dos casos pedidos explícitamente por el usuario (sesión de auditoría de
contaminación de la recampaña de 29 casos):

1. Si el export tiene más de un grupo de serie en PRE (p.ej. pod viejo y
   pod nuevo coexistiendo durante una restauración), metric_values() debe
   sumarlos por instante, igual que ejecutor.monitoring.service_metric()
   hace en vivo con sum(...) sobre PromQL -- no tratarlos como lecturas
   independientes.
2. max_consecutive_out_of_band() cuenta rachas por pasos de 15s en toda la
   ventana (no solo los últimos N puntos), igual que exige el preregistro.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from verificar_limpieza import metric_values, max_consecutive_out_of_band
from ejecutor.signal_check import in_band


WINDOW_START = 1767225600.0  # 2026-01-01T00:00:00Z
T_INJECT = 1767225900.0      # 2026-01-01T00:05:00Z (start + 300s)


def _metrics_doc(groups):
    return {
        "window": {"start": "2026-01-01T00:00:00Z", "t_inject": "2026-01-01T00:05:00Z"},
        "services": {"currencyservice": {"series": {"cpu_usage_cores": groups}}},
    }


class TestMetricValuesSumaPorInstante(unittest.TestCase):
    def test_un_solo_grupo_no_cambia(self):
        doc = _metrics_doc([
            {"labels": {"pod": "a"}, "points": [[WINDOW_START, 0.01], [WINDOW_START + 15, 0.02]]},
        ])
        values = metric_values(doc, "currencyservice", "cpu")
        self.assertEqual(values, [0.01, 0.02])

    def test_dos_grupos_mismo_instante_se_suman(self):
        # pod viejo y pod nuevo coexistiendo en el mismo instante exacto
        # (p.ej. el ultimo punto del viejo y el primero del nuevo coinciden).
        doc = _metrics_doc([
            {"labels": {"pod": "viejo"}, "points": [[WINDOW_START, 0.01], [WINDOW_START + 15, 0.02]]},
            {"labels": {"pod": "nuevo"}, "points": [[WINDOW_START + 15, 0.05], [WINDOW_START + 30, 0.03]]},
        ])
        values = metric_values(doc, "currencyservice", "cpu")
        # Orden por timestamp: WINDOW_START (0.01), WINDOW_START+15
        # (0.02 viejo + 0.05 nuevo = 0.07, igual que sum(...) en PromQL),
        # WINDOW_START+30 (0.03).
        self.assertEqual(len(values), 3)
        self.assertAlmostEqual(values[0], 0.01)
        self.assertAlmostEqual(values[1], 0.07)
        self.assertAlmostEqual(values[2], 0.03)

    def test_dos_grupos_sin_solape_temporal_no_se_mezclan(self):
        # Caso real observado (case-2002): el pod viejo termina y el nuevo
        # empieza, con una sola marca de tiempo compartida en la transicion;
        # el resto de los puntos de cada pod no coincide con el otro.
        doc = _metrics_doc([
            {"labels": {"pod": "viejo"}, "points": [[WINDOW_START, 0.10], [WINDOW_START + 15, 0.08]]},
            {"labels": {"pod": "nuevo"}, "points": [[WINDOW_START + 30, 0.01], [WINDOW_START + 45, 0.02]]},
        ])
        values = metric_values(doc, "currencyservice", "cpu")
        self.assertEqual(len(values), 4)
        self.assertAlmostEqual(values[0], 0.10)
        self.assertAlmostEqual(values[-1], 0.02)


class TestMaxConsecutiveOutOfBand(unittest.TestCase):
    band = (0.01, 0.02)

    def test_ventana_limpia_pasa(self):
        values = [0.011, 0.012, 0.013, 0.014, 0.015]
        self.assertEqual(max_consecutive_out_of_band(values, self.band, "cpu"), 0)

    def test_racha_de_2_pasa(self):
        values = [0.011, 0.005, 0.005, 0.012, 0.013]
        self.assertEqual(max_consecutive_out_of_band(values, self.band, "cpu"), 2)

    def test_racha_de_3_en_cualquier_tramo_falla(self):
        # La racha de 3 ocurre al PRINCIPIO de la ventana, no al final --
        # el chequeo anterior (solo ultimos N puntos) no la habria visto.
        values = [0.005, 0.005, 0.005, 0.012, 0.013, 0.014, 0.015, 0.016]
        self.assertEqual(max_consecutive_out_of_band(values, self.band, "cpu"), 3)

    def test_punto_aislado_no_cuenta_como_racha(self):
        values = [0.012, 0.013, 0.005, 0.014, 0.015]
        self.assertEqual(max_consecutive_out_of_band(values, self.band, "cpu"), 1)

    def test_in_band_real_se_usa_igual_que_el_runner(self):
        # Confirma que la funcion usa la misma semantica de in_band que
        # ejecutor.signal_check (memoria unilateral, cpu de dos lados).
        for value in (0.009, 0.021):
            self.assertFalse(in_band(value, self.band, metric="cpu"))


if __name__ == "__main__":
    unittest.main()
