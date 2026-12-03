import os
import zmq
import numpy as np
from typing import Tuple

context = zmq.Context()
socket = None
_last_endpoint = None
_auth_token = ''


def build_endpoint(adr: str = None, port: int = None, endpoint: str = None) -> str:
    explicit = endpoint or os.environ.get('HWLAYER_ENDPOINT', '').strip()
    if explicit:
        return explicit
    host = (adr or os.environ.get('HWLAYER_HOST') or '127.0.0.1').strip()
    resolved_port = int(port or os.environ.get('HWLAYER_PORT') or 3117)
    return f"tcp://{host}:{resolved_port}"


def start_socket(adr: str = None, port: int = None, token: str = None, endpoint: str = None) -> bool:
    global socket, _last_endpoint, _auth_token
    if socket is not None:
        socket.close()
    if adr is not None or port is not None or endpoint is not None or _last_endpoint is None:
        _last_endpoint = build_endpoint(adr=adr, port=port, endpoint=endpoint)
    if token is not None:
        _auth_token = str(token)
    elif not _auth_token:
        _auth_token = os.environ.get('HWLAYER_TOKEN', '')

    socket = context.socket(zmq.REQ)
    socket.connect(_last_endpoint)
    socket.RCVTIMEO = 5000  # ms
    socket.SNDTIMEO = 5000  # ms
    socket.setsockopt(zmq.LINGER, 0)
    return True


def _with_auth(request: dict) -> dict:
    if _auth_token:
        request['TOKEN'] = _auth_token
    return request


def capture_image(capture_settings={}) -> Tuple[bool, np.ndarray]:
    if socket is None:
        start_socket()

    request = _with_auth(capture_settings.copy())
    request['CMD'] = 'capture'

    try:
        socket.send_json(request)
        response = socket.recv_json()
        if 'error' in response:
            return False, response['error']
        frame = socket.recv(copy=False)
        image = np.frombuffer(frame, dtype=response['dtype']).copy()
        image = image.reshape(response['shape'])
        return True, image
    except Exception as e:
        start_socket()  # reset REQ socket state after timeout/error
        return False, f"ZMQ error: {e}"


def is_ready():
    if socket is None:
        start_socket()

    request = _with_auth({'CMD': 'ready'})
    try:
        socket.send_json(request)
        response = socket.recv_json()
        if 'error' in response:
            return False
        return bool(response.get('msg', False))
    except Exception:
        start_socket()
        return False
