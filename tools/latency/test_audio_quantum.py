import unittest
from unittest.mock import call, patch

import audio_quantum as aq


class QuantumTests(unittest.TestCase):
    def test_running_counters_exclude_cold_snapshot_and_other_nodes(self):
        samples = aq.counters("""S ID QUANT RATE WAIT BUSY W/Q B/Q ERR FORMAT NAME
C   38      0      0    ---     ---   ---   ---     0                  gk-game
R   38   1024  48000 620.0us  44.4us  0.03  0.00  5794     F32P 2 48000 gk-game
R   81    480  48000 331.6us  53.3us  0.02  0.00  68819    S16LE 2 48000  + gakumas.exe
R   82    480  48000 388.6us 166.4us  0.02  0.01  72436   F32LE 12 48000  + another.exe
R   81    480  48000 331.6us  53.3us  0.02  0.00  68823    S16LE 2 48000  + gakumas.exe""")
        self.assertEqual(samples, {("gk-game", "38"): [(1024, 5794)],
                                   ("gakumas.exe", "81"): [(480, 68819), (480, 68823)]})

    @patch.object(aq, "command", return_value="")
    def test_unknown_setting_is_never_changed(self, command):
        with self.assertRaises(SystemExit):
            aq.compare(8)
        command.assert_called_once_with(*aq.METADATA)

    @patch.object(aq, "report", side_effect=KeyboardInterrupt)
    @patch.object(aq.time, "sleep")
    @patch.object(aq, "command", return_value="update: id:0 key:'clock.force-quantum' value:'512' type:''")
    def test_interrupted_comparison_restores_previous_setting(self, command, *_):
        with self.assertRaises(KeyboardInterrupt):
            aq.compare(8)
        self.assertEqual(command.call_args_list, [
            call(*aq.METADATA), call(*aq.METADATA, "256"), call(*aq.METADATA, "512"),
        ])
