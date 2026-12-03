import os
import sys
import threading
import unittest
import zmq

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
	sys.path.insert(0, REPO_ROOT)

import hwlayer.client as hwclient


class HwlayerTcpClientTestCase(unittest.TestCase):

	def tearDown(self):
		if hwclient.socket is not None:
			hwclient.socket.close()
			hwclient.socket = None
		hwclient._last_endpoint = None
		hwclient._auth_token = ''

	def test_build_endpoint_defaults_and_overrides(self):
		self.assertEqual(hwclient.build_endpoint(), 'tcp://127.0.0.1:3117')
		self.assertEqual(hwclient.build_endpoint(adr='192.168.1.50', port=4000), 'tcp://192.168.1.50:4000')
		self.assertEqual(hwclient.build_endpoint(endpoint='ipc:///tmp/custom_hw'), 'ipc:///tmp/custom_hw')

	def test_tcp_ready_with_shared_token(self):
		ctx = zmq.Context()
		rep = ctx.socket(zmq.REP)
		port = rep.bind_to_random_port('tcp://127.0.0.1')
		rep.RCVTIMEO = 3000

		expected_token = 'secret-hw-token'
		received = []

		def _serve_two():
			try:
				for _ in range(2):
					req = rep.recv_json()
					received.append(req)
					if req.get('TOKEN') != expected_token:
						rep.send_json({'msg': 'error', 'error': 'Unauthorized'})
					else:
						rep.send_json({'msg': True})
			finally:
				rep.close()
				ctx.term()

		t = threading.Thread(target=_serve_two, daemon=True)
		t.start()

		# Wrong token -> rejected (returns False)
		hwclient.start_socket(adr='127.0.0.1', port=port, token='wrong-token')
		self.assertFalse(hwclient.is_ready())

		# Correct token -> succeeds (returns True)
		hwclient.start_socket(adr='127.0.0.1', port=port, token=expected_token)
		self.assertTrue(hwclient.is_ready())

		t.join(timeout=3.0)
		self.assertEqual(len(received), 2)
		self.assertEqual(received[1]['CMD'], 'ready')
		self.assertEqual(received[1]['TOKEN'], expected_token)


if __name__ == '__main__':
	unittest.main()
