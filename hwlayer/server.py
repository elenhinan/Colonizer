import hmac
import os
import sys
import zmq
import time
from settings import settings
from hwlayer.hwlog import logging
from hwlayer.illumination import illumination

log = logging.getLogger('Server')
log.info("Starting server")

# declare variables
camera = None
socket = None
auth_token = ''

def start_socket():
   global socket, auth_token
   hw_cfg = settings._data.get('hwlayer', {}) if isinstance(settings._data, dict) else {}
   endpoint = os.environ.get('HWLAYER_ENDPOINT', '').strip()
   if not endpoint:
      bind_host = (os.environ.get('HWLAYER_BIND') or hw_cfg.get('bind') or '0.0.0.0').strip()
      port = int(os.environ.get('HWLAYER_PORT') or hw_cfg.get('port') or 3117)
      endpoint = f"tcp://{bind_host}:{port}"
   auth_token = os.environ.get('HWLAYER_TOKEN', hw_cfg.get('token', '')) or ''

   context = zmq.Context()
   log.info(f'Creating ZeroMQ socket on {endpoint}')
   try:
      socket = context.socket(zmq.REP)
      socket.bind(endpoint)
   except Exception as e:
      log.error(f'Could not create ZeroMQ socket on {endpoint}: {e}')
      raise

from hwlayer.picamera import PiHQCamera2
def start_camera():
   global camera
   log.info('Setting up camera')
   camera = PiHQCamera2()

def start_illumination():
   illumination.clear()
   illumination.set_status(True)
   illumination.run()

def main():
   # time to wait for request before doing housekeeping
   timeout = 5000 # ms
   prev_request = None

   while True:
      if socket.poll(timeout):
         request = socket.recv_json()
         req_token = request.pop('TOKEN', '')
         if auth_token and not hmac.compare_digest(str(req_token), str(auth_token)):
            log.warning('Rejected unauthorized ZeroMQ request')
            socket.send_json({'msg': 'error', 'error': 'Unauthorized'})
            continue
         request.setdefault('cam_resolution', None)
         cmd = request.pop('CMD')

         if cmd == 'ready':
            camera.ready_cam()
            response = {
               'msg' : camera.isReady()
            }
            socket.send_json(response)
            continue

         if cmd == 'status':
            illumination.set_status(request['led_status'])
            illumination.run()
            response = {
               'msg' : 'ok'
            }
            socket.send_json(response)
            continue

         #for key, value in settings['camera'].items():
         #    request.setdefault(key, value)

         # if capturing array
         if cmd == 'capture':
            # time capture
            t0 = time.time_ns()

            # check if settings changed
            if True: #request != prev_request:
               camera.set_exposure(request['cam_exposure'])
               camera.set_gain(request.get('cam_gain', 4.0))
               camera.set_whitebalance(request['cam_wb'][0],request['cam_wb'][1])
               camera.set_crop(request['cam_crop'])
               camera.set_resolution(request['cam_resolution'])
               camera.set_flip(request['cam_hflip'], request['cam_vflip'])
               camera.set_rotation(request['cam_rotation'])
               prev_request = request

            try:
               log.debug(request)
               illumination.set_top(request['led_top'])
               illumination.set_ring(request['led_ring'])
               illumination.run()
               time.sleep(request['led_wait'])
               image = camera.capture_array()
               illumination.clear()
               response = {
                  'msg:'  : 'ok',
                  'dtype' : str(image.dtype),
                  'shape' : image.shape
               }
               socket.send_json(response, flags=zmq.SNDMORE)
               socket.send(image, copy=True)

               t1 = time.time_ns()
               log.debug(f"Response time {(t1-t0)*1e-6:.0f} ms")
                  
            except Exception as e:
               logging.error(e)
               response = {
                  'msg'   : 'error',
                  'error' : f"Could not perform {cmd} command"
               }
               socket.send_json(response)
               log.error(response['error'])
               
      camera.update()

if __name__ == '__main__':
   # load settings
   start_illumination()
   start_socket()
   start_camera()
   try:
      main()
   except KeyboardInterrupt:
      log.info("Shutting down")