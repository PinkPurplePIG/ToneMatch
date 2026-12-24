"""Defense in depth for the local service. Does not control native code or the OS."""
import sys


def _local_only(event, args):
    # The server only accepts requests. No application component needs to dial out.
    if event in ('socket.connect', 'socket.sendto', 'socket.sendmsg'):
        raise PermissionError('Outbound Python sockets are disabled in ToneMatch')
    if event == 'socket.bind':
        address = args[1]
        if not isinstance(address, tuple) or address[0] != '127.0.0.1':
            raise PermissionError('ToneMatch requires a loopback listener')


sys.addaudithook(_local_only)
