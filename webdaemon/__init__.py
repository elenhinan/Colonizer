#!/usr/bin/env python3
import os
import logging
from redis import Redis
from flask import Flask
from flask_session import Session
from settings import settings, get_secret
from .status import servicemonitor
from webdaemon.database import init_database, create_database
from webdaemon.version import __version__
import hwlayer.client as hwclient

# create flask app
app = Flask(__name__)
app.logger.setLevel(logging.INFO)
app.logger.info(f'Starting Colonizer v{__version__}')

# load settings
config_file = os.environ.get('SETTLEPLATE_CONFIG','default')
if not settings.init(config_file, app.logger):
	exit(1)

# config
app.config['SECRET_KEY'] = get_secret(),
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False,
app.config['TEMPLATES_AUTO_RELOAD'] = True

# Enable session
app.logger.info('Setting up local session storage...')
app.config['SESSION_TYPE'] = 'redis'
redis_host = os.environ.get('REDIS_HOST', 'localhost')
redis_port = int(os.environ.get('REDIS_PORT', '6379'))
app.config['SESSION_REDIS'] = Redis(host=redis_host, port=redis_port)
app.config['SESSION_COOKIE_SAMESITE'] = "Strict"
app.config['SESSION_COOKIE_NAME'] = 'Colonizer-App'
app.config['PERMANENT_SESSION_LIFETIME'] = settings['general']['timeout']
Session(app)

# initialize database
init_database(app)
create_database(app)

# initialize camera
hw_cfg = settings._data.get('hwlayer', {})
hw_host = os.environ.get('HWLAYER_HOST') or hw_cfg.get('host', '127.0.0.1')
hw_port = int(os.environ.get('HWLAYER_PORT') or hw_cfg.get('port', 3117))
hw_token = os.environ.get('HWLAYER_TOKEN', hw_cfg.get('token', ''))
app.logger.info(f'Connecting to RPI HW server ({hw_host}:{hw_port})...')
hwclient.start_socket(adr=hw_host, port=hw_port, token=hw_token)

app.logger.info('Setting up routes...')

# init service checker
servicemonitor.init(app)

import webdaemon.routes
