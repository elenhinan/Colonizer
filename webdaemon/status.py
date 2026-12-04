from threading import Timer, Thread
from webdaemon.database import db
from sqlalchemy import text
from settings import settings
from datetime import datetime, timedelta
import os
import hwlayer.client
from webdaemon.ntptools import get_host_ntp_status
from webdaemon.smbtools import ensure_smb_mounted

class ServiceMonitor(Timer):
	sleeptimer = 600
	interval = 30
	def __init__(self,):
		self._app = None
		self._status = {
			'sql': False,
			'camera': False,
			'storage': False,
			'ntp': False
		}
		self._lastaccess = datetime.now()
		self._lastupdate = datetime.now()
		super().__init__(self.interval, self.check_services)
		self.daemon = True

	@property
	def status(self):
		self._lastaccess = datetime.now()
		self._lastupdate = datetime.now()
		if ((self._lastaccess - self._lastupdate) > timedelta(seconds=self.interval)):
			self.check_services()
		return self._status.copy()

	def init(self, app):
		self._app = app
		Thread(target=self.check_services, daemon=True).start()
		self.start()

	def run(self):
		while not self.finished.wait(self.interval):
			self.function(*self.args, **self.kwargs)

	def check_services(self):
		# if inactive for a while, do not update
		if (datetime.now() - self._lastaccess) > timedelta(seconds=self.sleeptimer):
			return
		# check sql status
		try:
			with self._app.app_context():
				db.session.execute(text('SELECT 1'))
		except:
			self._status['sql'] = False
		else:
			self._status['sql'] = True

		# check camera status
		self._status['camera'] = hwlayer.client.is_ready()

		# auto-mount SMB share if enabled, then check storage mount status
		smb_cfg = settings._data.get('smb', {})
		if smb_cfg.get('enabled'):
			ensure_smb_mounted(smb_cfg)
		mountpoint = smb_cfg.get('mountpoint') or '/mnt/data'
		self._status['storage'] = os.path.ismount(mountpoint)

		# check NTP time sync status
		self._status['ntp'] = bool(get_host_ntp_status().get('synchronized', False))

		# timestamp status
		self._lastupdate = datetime.now()

servicemonitor = ServiceMonitor()