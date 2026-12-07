import os
import unittest
from unittest import mock

from support import IS_WINDOWS, OrquestaTestCase, write_file

import orquesta_registro as registro


class ConfigTests(OrquestaTestCase):
    def setUp(self):
        super().setUp()
        patcher = self.patched_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        # a read without a directory uses the working directory, which must not be a real repo
        previous = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, previous)

    def set_config(self, key, value):
        self.git("config", "--global", key, value)

    def test_reads_the_new_key(self):
        self.set_config("orquesta.mode", "claude")
        self.assertEqual(registro.config_value("orquesta.mode"), "claude")

    def test_reads_the_old_key_when_the_new_one_has_no_value(self):
        self.set_config("orquesta.modo", "claude")
        self.assertEqual(registro.config_value("orquesta.mode"), "claude")

    def test_the_new_key_wins_when_both_have_a_value(self):
        self.set_config("orquesta.modo", "mixto")
        self.set_config("orquesta.mode", "claude")
        self.assertEqual(registro.config_value("orquesta.mode"), "claude")

    def test_an_empty_new_value_counts_as_no_value(self):
        self.set_config("orquesta.modo", "mixto")
        self.set_config("orquesta.mode", "")
        self.assertEqual(registro.config_value("orquesta.mode"), "mixed")

    def test_mixto_is_normalized_to_mixed(self):
        for key, value in (("orquesta.modo", "mixto"), ("orquesta.mode", "mixto"), ("orquesta.mode", "Mixto")):
            with self.subTest(key=key, value=value):
                self.git("config", "--global", "--unset-all", "orquesta.modo", check=False)
                self.git("config", "--global", "--unset-all", "orquesta.mode", check=False)
                self.set_config(key, value)
                self.assertEqual(registro.config_value("orquesta.mode"), "mixed")

    def test_other_values_are_returned_as_they_are(self):
        self.set_config("orquesta.mode", "claude")
        self.assertEqual(registro.config_value("orquesta.mode"), "claude")
        self.set_config("orquesta.mode", "mixed")
        self.assertEqual(registro.config_value("orquesta.mode"), "mixed")

    def test_default_when_neither_key_has_a_value(self):
        self.assertIsNone(registro.config_value("orquesta.mode"))
        self.assertEqual(registro.config_value("orquesta.mode", default="claude"), "claude")

    def test_extra_git_options_reach_the_old_key_too(self):
        self.set_config("orquesta.limpieza", "yes")
        self.assertEqual(registro.config_value("orquesta.cleanup", args=("--type=bool",)), "true")
        self.assertEqual(registro.config_value("orquesta.cleanup"), "yes")

    def test_bool_uses_the_legacy_key_when_the_new_value_is_empty(self):
        self.set_config("orquesta.limpieza", "yes")
        self.set_config("orquesta.cleanup", "")
        args = ("--global", "--type=bool")
        self.assertEqual(registro.config_value("orquesta.cleanup", args=args), "true")
        self.assertEqual(registro.config_key_in_use("orquesta.cleanup", args=args), "orquesta.limpieza")
        self.set_config("orquesta.cleanup", "false")
        self.assertEqual(registro.config_value("orquesta.cleanup", args=args), "false")
        self.assertEqual(registro.config_key_in_use("orquesta.cleanup", args=args), "orquesta.cleanup")

    def test_implicit_bool_is_still_true(self):
        self.set_config("orquesta.limpieza", "false")
        with open(self.env["GIT_CONFIG_GLOBAL"], "a", encoding="utf-8", newline="\n") as config:
            config.write("[orquesta]\n\tcleanup\n")
        args = ("--global", "--type=bool")
        self.assertEqual(registro.config_value("orquesta.cleanup", args=args), "true")
        self.assertEqual(registro.config_key_in_use("orquesta.cleanup", args=args), "orquesta.cleanup")

    def test_reads_the_config_of_the_given_directory(self):
        repo = self.git_repo(os.path.join(self.tmp, "repo"), remote=False)
        self.git("config", "orquesta.directo", "true", cwd=repo)
        self.assertIsNone(registro.config_value("orquesta.direct"))
        self.assertEqual(registro.config_value("orquesta.direct", directory=repo), "true")
        self.assertIsNone(registro.config_value("orquesta.direct", directory=repo, args=("--global",)))

    def test_a_key_without_alias_is_read_as_it_is(self):
        self.assertEqual(registro.config_value("user.name"), "Orquesta Test")

    def test_every_alias_reads_through_to_the_old_key(self):
        for new, old in registro.CONFIG_ALIASES.items():
            with self.subTest(key=new):
                self.set_config(old, "value")
                self.assertEqual(registro.config_value(new), "value")
                self.git("config", "--global", "--unset-all", old)

    def test_key_in_use_is_the_new_key_when_neither_has_a_value(self):
        self.assertEqual(registro.config_key_in_use("orquesta.compare"), "orquesta.compare")

    def test_key_in_use_is_the_old_key_when_only_it_has_a_value(self):
        self.set_config("orquesta.comparar", "3")
        self.assertEqual(registro.config_key_in_use("orquesta.compare"), "orquesta.comparar")

    def test_key_in_use_is_the_new_key_when_it_has_a_value(self):
        self.set_config("orquesta.compare", "1")
        self.assertEqual(registro.config_key_in_use("orquesta.compare"), "orquesta.compare")
        self.set_config("orquesta.comparar", "3")
        self.assertEqual(registro.config_key_in_use("orquesta.compare"), "orquesta.compare")

    def test_key_in_use_zero_counts_as_a_value(self):
        self.set_config("orquesta.comparar", "0")
        self.assertEqual(registro.config_key_in_use("orquesta.compare"), "orquesta.comparar")

    def test_key_in_use_honors_extra_git_options_and_the_directory(self):
        repo = self.git_repo(os.path.join(self.tmp, "repo"), remote=False)
        self.git("config", "orquesta.comparar", "2", cwd=repo)
        self.assertEqual(registro.config_key_in_use("orquesta.compare", args=("--global",)), "orquesta.compare")
        self.assertEqual(registro.config_key_in_use("orquesta.compare", directory=repo), "orquesta.comparar")

    def test_key_without_alias_is_its_own_key_in_use(self):
        self.assertEqual(registro.config_key_in_use("user.name"), "user.name")


class EnvTests(OrquestaTestCase):
    def env_with(self, **values):
        env = {k: v for k, v in self.env.items() if not k.startswith("ORQUESTA_")}
        env.update(values)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_reads_the_new_name(self):
        with self.env_with(ORQUESTA_MODEL="opus"):
            self.assertEqual(registro.env_value("ORQUESTA_MODEL"), "opus")

    def test_reads_the_old_name_when_the_new_one_is_not_defined(self):
        with self.env_with(ORQUESTA_MODELO="sonnet"):
            self.assertEqual(registro.env_value("ORQUESTA_MODEL"), "sonnet")

    def test_the_new_name_wins_when_both_are_defined(self):
        with self.env_with(ORQUESTA_MODEL="opus", ORQUESTA_MODELO="sonnet"):
            self.assertEqual(registro.env_value("ORQUESTA_MODEL"), "opus")

    def test_an_empty_new_value_counts_as_not_defined(self):
        with self.env_with(ORQUESTA_MODEL="", ORQUESTA_MODELO="sonnet"):
            self.assertEqual(registro.env_value("ORQUESTA_MODEL"), "sonnet")

    def test_default_when_none_is_defined(self):
        with self.env_with():
            self.assertIsNone(registro.env_value("ORQUESTA_MODEL"))
            self.assertEqual(registro.env_value("ORQUESTA_MODEL", "fallback"), "fallback")

    def test_a_name_without_alias_is_read_as_it_is(self):
        with self.env_with(ORQUESTA_DIR="/somewhere", ORQUESTA_PYTHON="/python"):
            self.assertEqual(registro.env_value("ORQUESTA_DIR"), "/somewhere")
            self.assertEqual(registro.env_value("ORQUESTA_PYTHON"), "/python")

    def test_every_alias_reads_through_to_the_old_name(self):
        for new, old in registro.ENV_ALIASES.items():
            with self.subTest(name=new), self.env_with(**{old: "value"}):
                self.assertEqual(registro.env_value(new), "value")

    def test_the_alias_table_matches_the_contract(self):
        self.assertEqual(
            registro.ENV_ALIASES,
            {
                "ORQUESTA_ACCOUNTS": "ORQUESTA_CUENTAS",
                "ORQUESTA_CODEX_ACCOUNTS": "ORQUESTA_CODEX_CUENTAS",
                "ORQUESTA_DATA": "ORQUESTA_DATOS",
                "ORQUESTA_SHELL_RC": "ORQUESTA_ZSHRC",
                "ORQUESTA_MODEL": "ORQUESTA_MODELO",
                "ORQUESTA_PERMISSION_MODE": "ORQUESTA_PERMISOS",
                "ORQUESTA_PR_LIMIT": "ORQUESTA_LIMITE_PR",
            },
        )
        self.assertEqual(
            registro.CONFIG_ALIASES,
            {
                "orquesta.mode": "orquesta.modo",
                "orquesta.cleanup": "orquesta.limpieza",
                "orquesta.direct": "orquesta.directo",
                "orquesta.compare": "orquesta.comparar",
                "orquesta.codexAccounts": "orquesta.codexCuentas",
                "orquesta.codexReserve": "orquesta.codexReserva",
                "orquesta.codexModel": "orquesta.codexModelo",
            },
        )
        self.assertEqual(registro.VALUE_ALIASES, {"orquesta.mode": {"mixto": "mixed"}})


class DataDirTests(OrquestaTestCase):
    def env_with(self, **values):
        env = {k: v for k, v in self.env.items() if not k.startswith("ORQUESTA_")}
        env.update(values)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_orquesta_data_sets_the_directory(self):
        target = os.path.join(self.tmp, "chosen")
        with self.env_with(ORQUESTA_DATA=target):
            self.assertEqual(registro.directorio_de_datos(), target)
        self.assertTrue(os.path.isdir(target))

    def test_orquesta_datos_still_works(self):
        target = os.path.join(self.tmp, "old-name")
        with self.env_with(ORQUESTA_DATOS=target):
            self.assertEqual(registro.directorio_de_datos(), target)
        self.assertTrue(os.path.isdir(target))

    def test_orquesta_data_wins_over_orquesta_datos(self):
        new = os.path.join(self.tmp, "new")
        old = os.path.join(self.tmp, "old")
        with self.env_with(ORQUESTA_DATA=new, ORQUESTA_DATOS=old):
            self.assertEqual(registro.directorio_de_datos(), new)
        self.assertFalse(os.path.exists(old))

    def test_default_depends_on_the_system(self):
        if IS_WINDOWS:
            expected = os.path.join(self.env["LOCALAPPDATA"], "orquesta")
        else:
            expected = os.path.join(self.home, ".local", "share", "orquesta")
        with self.env_with():
            self.assertEqual(os.path.normpath(registro.directorio_de_datos()), os.path.normpath(expected))
        self.assertTrue(os.path.isdir(expected))

    def test_reading_lines_uses_the_same_directory(self):
        line = '{"evento": "uno"}\n'
        junk = "not json\n[1, 2]\n"
        new = os.path.join(self.tmp, "new")
        old = os.path.join(self.tmp, "old")
        default = os.path.join(self.home, ".local", "share", "orquesta")
        if IS_WINDOWS:
            default = os.path.join(self.env["LOCALAPPDATA"], "orquesta")
        cases = (
            ({"ORQUESTA_DATA": new}, new),
            ({"ORQUESTA_DATOS": old}, old),
            ({"ORQUESTA_DATA": new, "ORQUESTA_DATOS": old}, new),
            ({}, default),
        )
        for env, directory in cases:
            with self.subTest(env=env):
                write_file(os.path.join(directory, registro.METRICAS), junk + line)
                with self.env_with(**env):
                    self.assertEqual(list(registro.leer_lineas(registro.METRICAS)), [{"evento": "uno"}])

    def test_reading_lines_does_not_create_the_directory(self):
        target = os.path.join(self.tmp, "absent")
        with self.env_with(ORQUESTA_DATA=target):
            self.assertEqual(list(registro.leer_lineas(registro.METRICAS)), [])
        self.assertFalse(os.path.exists(target))

    def test_appended_lines_are_read_back(self):
        with self.env_with(ORQUESTA_DATOS=os.path.join(self.tmp, "old-name")):
            self.assertTrue(registro.agregar_linea(registro.METRICAS, {"evento": "dos"}))
            self.assertEqual(list(registro.leer_lineas(registro.METRICAS)), [{"evento": "dos"}])

    def test_unknown_format_text_points_to_orquesta_formats(self):
        self.assertEqual(registro.REVISAR_FORMATOS, "check with orquesta formats")
        self.assertEqual(
            registro.texto_de_formato_desconocido(["message.usage"]),
            "formato desconocido (falta message.usage) · check with orquesta formats",
        )


if __name__ == "__main__":
    unittest.main()
