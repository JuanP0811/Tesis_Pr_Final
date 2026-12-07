import unittest

from ejecutor.console import LeakedSecretInConsole, sanitize_check


class TestConsoleSanitize(unittest.TestCase):
    def test_allows_clean_text(self):
        sanitize_check("[case-2001] fase=inyectado t_inject_registrado=true")

    def test_rejects_service_name(self):
        with self.assertRaises(LeakedSecretInConsole):
            sanitize_check("inyectando en checkoutservice")

    def test_rejects_fault_type(self):
        with self.assertRaises(LeakedSecretInConsole):
            sanitize_check("tipo=crashloop aplicado")

    def test_rejects_sensitive_var_name(self):
        with self.assertRaises(LeakedSecretInConsole):
            sanitize_check("quitando SHIPPING_SERVICE_ADDR")

    def test_case_insensitive(self):
        with self.assertRaises(LeakedSecretInConsole):
            sanitize_check("CurrencyService con problemas")


if __name__ == "__main__":
    unittest.main()
