"""Guard the distinction between loaded-image verification and RAM mutation."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'Tools'))
from experiment_single_code_bank import SingleCodeBankExperiment
from experiment_uhd_pool_layout import UhdPoolLayoutExperiment, construct, OFFSET


class Host:
    def __init__(self, packed=False):
        self.memory = bytearray((ROOT / 'Analysis/beaune-spu.bin').read_bytes())
        if packed:
            self.memory[0x139e90:0x139e98] = SingleCodeBankExperiment.AFTER
            self.memory[OFFSET:OFFSET + 0x818] = construct()[1]
        self.writes, self.flushes, self.indexed, self.hooks = [], [], [], []
        self.cpu = self
        self.ucmod = SimpleNamespace(UC_HOOK_CODE=1)

    def mem_read(self, address, size):
        return self.memory[address:address + size]

    def mem_write(self, address, value):
        self.writes.append((address, bytes(value)))
        self.memory[address:address + len(value)] = value

    def ctl_remove_cache(self, *args): self.flushes.append(args)
    def _index_instructions(self, *args): self.indexed.append(args)
    def hook_add(self, *args, **kwargs): self.hooks.append((args, kwargs))


class PreinstalledTests(unittest.TestCase):
    def test_loaded_candidate_is_verified_without_mutation(self):
        host = Host(packed=True)
        before = bytes(host.memory)
        SingleCodeBankExperiment(host, ROOT, 5, preinstalled=True)
        UhdPoolLayoutExperiment(host, ROOT, preinstalled=True)
        self.assertEqual(bytes(host.memory), before)
        self.assertEqual((host.writes, host.flushes, host.indexed), ([], [], []))
        self.assertEqual(len(host.hooks), 1)

    def test_existing_postload_experiment_still_changes_only_expected_bytes(self):
        host = Host()
        SingleCodeBankExperiment(host, ROOT, 5)
        UhdPoolLayoutExperiment(host, ROOT)
        self.assertEqual(host.memory, Host(packed=True).memory)
        self.assertEqual([a for a, _ in host.writes], [0x139e90, OFFSET])
        self.assertEqual(len(host.flushes), 2)

    def test_preinstalled_rejects_unpatched_or_corrupted_code(self):
        for address in (None, 0x139e94, 0x100):
            host = Host(packed=address is not None)
            if address is not None: host.memory[address] ^= 1
            with self.assertRaises(ValueError):
                SingleCodeBankExperiment(host, ROOT, 5, preinstalled=True)
            self.assertEqual(host.writes, [])

    def test_preinstalled_rejects_wrong_table(self):
        host = Host(packed=True)
        host.memory[OFFSET + 8] ^= 1
        with self.assertRaises(ValueError):
            UhdPoolLayoutExperiment(host, ROOT, preinstalled=True)
        self.assertEqual(host.writes, [])


if __name__ == '__main__': unittest.main()
