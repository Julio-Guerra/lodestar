import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestIniConfig(unittest.TestCase):
    def test_b1_key_value_in_section(self):
        text = "[server]\n  # listening address\nhost =  example.com \n  port =  8080 "
        self.assertEqual(impl.parse(text), {"server.host": "example.com", "server.port": 8080})

    def test_b2_comments_and_blank_lines(self):
        text = "# top comment\n\n[app]\n    ; indented note\n   \n  # another note\nname = demo"
        self.assertEqual(impl.parse(text), {"app.name": "demo"})

    def test_b3_typed_values(self):
        text = "[flags]\n  # typed values\ndebug = TRUE\nverbose = no\nretries = -3\ntag = 42x"
        self.assertEqual(impl.parse(text),
                         {"flags.debug": True, "flags.verbose": False, "flags.retries": -3, "flags.tag": "42x"})

    def test_b4_keys_before_first_section(self):
        text = "  # global settings\nname = demo\n[db]\nport = 5432"
        self.assertEqual(impl.parse(text), {"name": "demo", "db.port": 5432})

    def test_b5_duplicate_key(self):
        text = "[db]\n  # primary\nport = 5432\nhost = a\nport=6543"
        with self.assertRaises(impl.ConfigError) as cm:
            impl.parse(text)
        self.assertEqual(cm.exception.line, 5)

    def test_b6_malformed_line(self):
        text = "[db]\n  # primary\nhost = a\nthis line has no equals sign"
        with self.assertRaises(impl.ConfigError) as cm:
            impl.parse(text)
        self.assertEqual(cm.exception.line, 4)


if __name__ == "__main__":
    unittest.main()
