#!/usr/bin/env python
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "science_catalog.settings")
import django
django.setup()
from catalog.storage import workspace_lock
from catalog.backups import recover_interrupted_restore

with workspace_lock():
    recover_interrupted_restore()
from django.core.management import execute_from_command_line
execute_from_command_line(sys.argv)
