import unittest

from apk_audit.report_html import _marketing


def screen(requirements):
    return {'title': 'Màn Splash', 'level': 'check', 'id_issues': 0, 'flow_level': 'check', 'flow_label': 'Cần dev xem lại',
            'explanation': '', 'placements': [], 'requirements': requirements}


class ReportHtmlLegendTests(unittest.TestCase):
    def test_requirement_icons_are_explained_once_above_the_screens(self):
        html = ''.join(_marketing({'screens': [screen([{'text': 'Có gate', 'status': 'unknown', 'note': ''}]),
                                               screen([{'text': 'Có banner', 'status': 'ok', 'note': ''}])]}))
        self.assertEqual(html.count('Chú thích'), 1)
        for icon in ('✅', '❌', '❔', '➖'):
            self.assertIn(icon, html.split('Màn Splash')[0])
        self.assertIn('Chưa kiểm được', html)

    def test_no_legend_without_requirements(self):
        self.assertNotIn('Chú thích', ''.join(_marketing({'screens': [screen([])]})))


if __name__ == '__main__':
    unittest.main()
