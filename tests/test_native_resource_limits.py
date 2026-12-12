"""The configured resource policy reaches the actual Lean executable."""
import harness_support
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ir
import runtime_config
import pilot_common


class NativeResourceTests(unittest.TestCase):
    def test_helpers_local_proofs_and_fragment_still_launch_with_one_job(self):
        from audit_b_fixtures import fixture
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            cp,pp,bp,_=fixture(root/'case')
            plan,proofs=ir.load(pp),ir.load(bp)['proofs']
            with patch.object(subprocess,'Popen',wraps=subprocess.Popen) as launch:
                helper=ir.check_auxiliary(cp,plan,'T001','p','exact h_H001',out=root/'helper')
                local=ir.check(cp,plan,proofs,only='T001')
                fragment=ir.check(cp,plan,proofs)
            self.assertTrue(helper['auxiliary_valid'],helper)
            self.assertEqual(local['status'],'LOCAL-PROOF-CHECKED',local)
            self.assertEqual(fragment['status'],'FRAGMENT-ASSEMBLED',fragment)
            commands=[c.args[0] for c in launch.call_args_list if c.args and
                      str(c.args[0][-1]).endswith('.lean')]
            self.assertGreaterEqual(len(commands),3)
            for command in commands:
                with self.subTest(source=Path(command[-1]).name):
                    self.assertEqual(command.count('-j'),1)
                    self.assertEqual(command[command.index('-j')+1],'1')

    def test_heartbeat_config_rejects_unlimited_bool_negative_and_noninteger(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            for value in [0,-1,True,False,None,'20000000',2.5]:
                ir.write(root/'yui-config.json',{'lean':{'max_heartbeats':value}})
                with self.subTest(value=value),patch.object(runtime_config,'CORE',root),self.assertRaises(ValueError):
                    runtime_config.native_heartbeats()
            ir.write(root/'yui-config.json',{'lean':{'max_heartbeats':20000000}})
            with patch.object(runtime_config,'CORE',root):self.assertEqual(runtime_config.native_heartbeats(),20000000)

    def test_real_lean_reads_20m_and_shorter_call_deadline_is_recorded(self):
        with tempfile.TemporaryDirectory(prefix='native-limit-test-') as raw:
            work=Path(raw);(work/'output').mkdir()
            path=work/'output/Policy.lean'
            path.write_text('import Lean\nopen Lean Elab Command\nrun_cmd logInfo m!"actualHeartbeats={maxHeartbeats.get (← getOptions)}"\n')
            result=pilot_common.run_lean(path,work,timeout=20)
            self.assertEqual(result['exit_code'],0,result)
            self.assertIn('actualHeartbeats=20000000',result['stdout'])
            self.assertEqual(result['native_limits'],{'timeout_seconds':20,'max_heartbeats':20000000})

    def test_real_lean_deadline_reaps_process_and_preserves_policy(self):
        with tempfile.TemporaryDirectory(prefix='native-limit-timeout-') as raw:
            work=Path(raw);(work/'output').mkdir()
            path=work/'output/Slow.lean'
            path.write_text('import Lean\n#eval IO.sleep 5000\n')
            result=pilot_common.run_lean(path,work,timeout=.05)
            self.assertEqual(result['exit_code'],124,result)
            self.assertTrue(result['timed_out'])
            self.assertEqual(result['native_limits'],{'timeout_seconds':.05,'max_heartbeats':20000000})
            self.assertEqual(result['timeout_scope'],'native_call')


if __name__=='__main__':unittest.main()
