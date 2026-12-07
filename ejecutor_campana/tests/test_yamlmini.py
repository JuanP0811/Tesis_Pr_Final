import os
import unittest

from ejecutor.baseline import TARGET_SERVICES, baseline_from_yaml_text

CAMPANA_DIR = os.path.join(os.path.dirname(__file__), "..", "campana")


class TestYamlMiniOnFixtures(unittest.TestCase):
    def test_extracts_expected_fields_for_all_three_services(self):
        expected_env = {
            "checkoutservice": {
                "PAYMENT_SERVICE_ADDR": "paymentservice:50051",
                "PORT": "5050",
                "PRODUCT_CATALOG_SERVICE_ADDR": "productcatalogservice:3550",
                "SHIPPING_SERVICE_ADDR": "shippingservice:50051",
                "EMAIL_SERVICE_ADDR": "emailservice:5000",
                "CURRENCY_SERVICE_ADDR": "currencyservice:7000",
                "CART_SERVICE_ADDR": "cartservice:7070",
                "ENABLE_TRACING": "1",
                "OTEL_SERVICE_NAME": "checkoutservice",
                "COLLECTOR_SERVICE_ADDR": "jaeger.monitoring.svc.cluster.local:4317",
            },
            "currencyservice": {
                "PORT": "7000",
                "DISABLE_PROFILER": "1",
                "ENABLE_TRACING": "1",
                "OTEL_SERVICE_NAME": "currencyservice",
                "COLLECTOR_SERVICE_ADDR": "jaeger.monitoring.svc.cluster.local:4317",
            },
            "productcatalogservice": {
                "PORT": "3550",
                "DISABLE_PROFILER": "1",
                "ENABLE_TRACING": "1",
                "OTEL_SERVICE_NAME": "productcatalogservice",
                "COLLECTOR_SERVICE_ADDR": "jaeger.monitoring.svc.cluster.local:4317",
            },
        }
        for svc in TARGET_SERVICES:
            path = os.path.join(CAMPANA_DIR, f"{svc}_deployment.yaml")
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
            b = baseline_from_yaml_text(svc, text)
            self.assertEqual(b.limits_cpu, "200m")
            self.assertEqual(b.limits_memory, "128Mi")
            self.assertEqual(b.strategy_type, "RollingUpdate")
            self.assertEqual(b.max_surge, "25%")
            self.assertEqual(b.max_unavailable, "25%")
            self.assertEqual(b.env, expected_env[svc])


if __name__ == "__main__":
    unittest.main()
