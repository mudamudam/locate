#!/usr/bin/env python3
"""SSH helper to install python-snap7 and run S7 test."""
import paramiko, sys

HOST = sys.argv[1]
CMD = sys.argv[2]

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, 'firefly', "asdfghjkl;'", look_for_keys=False, allow_agent=False, timeout=10)

stdin, stdout, stderr = client.exec_command(CMD)
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print('[STDERR]', err)
client.close()
