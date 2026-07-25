import unittest

from script.mcrun_args import McrunParseError, parse_mcrun_message
from script.rcon_executor import MAX_RCON_COMMAND_BYTES


class McrunArgumentTests(unittest.TestCase):
    def test_basic_identifier_spaces_chinese_and_optional_slash(self):
        self.assertEqual(
            parse_mcrun_message('/mcrun 3 "stop"').server_identifier,
            "3",
        )
        self.assertEqual(
            parse_mcrun_message('/mcrun 十四 "list"').server_identifier,
            "十四",
        )
        self.assertEqual(
            parse_mcrun_message('/mcrun GTNH 2.9.0B1 "list"').server_identifier,
            "GTNH 2.9.0B1",
        )
        self.assertEqual(
            parse_mcrun_message('mcrun 14 "say 维护将在十分钟后开始"').command,
            "say 维护将在十分钟后开始",
        )
        self.assertEqual(
            parse_mcrun_message('/mcrun 3 "/save-all"').command,
            "save-all",
        )

    def test_json_quotes_and_backslashes_are_unescaped(self):
        parsed = parse_mcrun_message(
            '/mcrun 3 "tellraw @a {\\"text\\":\\"hello world\\"} path\\\\name"'
        )

        self.assertEqual(
            parsed.command,
            'tellraw @a {"text":"hello world"} path\\name',
        )

    def test_exact_utf8_byte_boundary_is_enforced(self):
        self.assertEqual(
            len(
                parse_mcrun_message(
                    f'/mcrun 1 "{"a" * MAX_RCON_COMMAND_BYTES}"'
                ).command
            ),
            MAX_RCON_COMMAND_BYTES,
        )
        with self.assertRaisesRegex(McrunParseError, "1446"):
            parse_mcrun_message(
                f'/mcrun 1 "{"测" * (MAX_RCON_COMMAND_BYTES // 3 + 1)}"'
            )

    def test_invalid_syntax_is_rejected(self):
        invalid = (
            ("/mcrun", "服务器名称或 ID"),
            ('/mcrun 3"stop"', "空格"),
            ("/mcrun 3 stop", "双引号"),
            ("/mcrun 3 'stop'", "双引号"),
            ('/mcrun 3 ""', "不能为空"),
            ('/mcrun 3 "stop', "结束双引号"),
            ('/mcrun 3 "stop" now', "不能再附加"),
            ('/mcrun 3 "say hi\nstop"', "控制字符"),
            ('/mcrun 3 "say hi\x7fstop"', "控制字符"),
            ('/mcrun 3 "say hi\u2028stop"', "控制字符"),
            ('/mcrun 3 "say hi\u2029stop"', "控制字符"),
        )
        for message, error in invalid:
            with self.subTest(message=message):
                with self.assertRaisesRegex(McrunParseError, error):
                    parse_mcrun_message(message)


if __name__ == "__main__":
    unittest.main()
