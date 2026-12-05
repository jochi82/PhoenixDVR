"""Settings > Network configuration: Ethernet and Wi-Fi addresses (DHCP or static, subnet
mask, gateway, DNS servers), and the Wi-Fi network page.

Addresses are typed with the remote's number keys on an address page: digits fill the
current part, Right moves to the next part, Left deletes, OK keeps it, Back cancels.
/usr/local/sbin/phoenix-network validates, saves (network.json) and applies the settings;
the same file and rules are used by the Windows installer."""
import json
from pathlib import Path
import re
import subprocess

TOOL = '/usr/local/sbin/phoenix-network'
SETTINGS = Path('/mnt/recording-disk/phoenix-pvr/settings/network.json')
NAMES = {'ethernet': 'Ethernet', 'wifi': 'Wi-Fi'}
TITLES = {'ethernet': 'ETHERNET', 'wifi': 'WI-FI ADDRESS'}
FIELDS = {'address': 'IP address', 'netmask': 'Subnet mask', 'gateway': 'Gateway',
          'dns0': 'DNS server 1', 'dns1': 'DNS server 2'}
DIGITS = {'D' + str(n): str(n) for n in range(10)}


def run_tool(*args, data=None, timeout=20):
    """Run phoenix-network; returns its JSON reply (or an error reply)."""
    try:
        result = subprocess.run([TOOL] + list(args), input=data, capture_output=True, text=True, timeout=timeout)
        lines = [x for x in result.stdout.splitlines() if x.startswith('{')]
        return json.loads(lines[-1]) if lines else {'ok': result.returncode == 0}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'ok': False, 'message': 'Network tool did not answer'}


def apply_later(name):
    """Apply in the background: a Wi-Fi restart takes up to a minute."""
    try:
        subprocess.Popen([TOOL, 'apply', name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def ip_text(parts):
    """Editor text: typed parts joined with dots, '_' where the next digit goes."""
    return '.'.join(parts) + ('_' if len(parts[-1]) < 3 else '') if parts else '_'


class NetworkSettings:
    def __init__(self, tool=run_tool, apply=apply_later, settings=SETTINGS):
        self.tool, self.apply, self.settings_file = tool, apply, settings
        self.draft = None      # interface being edited: name and its unsaved settings
        self.editing = None    # address page: field and the parts typed so far
        self.note = ''

    # ---- Saved settings and live status ----
    def saved(self):
        try:
            value = json.loads(self.settings_file.read_text(encoding='utf-8'))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def status(self):
        reply = self.tool('status')
        return reply if isinstance(reply, dict) and 'ethernet' in reply else {}

    @staticmethod
    def describe(state, settings):
        mode = 'manual' if (settings or {}).get('mode') == 'static' else 'automatic'
        if state.get('address'):
            return '%s (%s)' % (state['address'], mode)
        if state.get('link') is False and 'link' in state:
            return 'Not connected (%s)' % mode
        return 'No address yet (%s)' % mode

    # ---- Pages ----
    def refresh(self, menu):
        if menu.page == 'network':
            self.refresh_overview(menu)
        elif menu.page == 'net-iface':
            self.refresh_interface(menu)
        elif menu.page == 'net-edit':
            self.refresh_editor(menu)

    def refresh_overview(self, menu):
        menu.title = 'NETWORK CONFIGURATION'
        saved, live = self.saved(), self.status()
        wifi_state = menu.wifi_settings.state() if menu.wifi_settings.hardware() else None
        items = [('Ethernet: ' + self.describe(live.get('ethernet', {}), saved.get('ethernet')), 'ethernet')]
        if wifi_state is None:
            items.append(('Wi-Fi: This box has no Wi-Fi', None))
        else:
            network = wifi_state['ssid'] if wifi_state['configured'] else 'Not set up'
            if wifi_state['configured'] and not wifi_state['enabled']:
                network += ' (off)'
            items.append(('Wi-Fi network: ' + network, 'wifi-network'))
            items.append(('Wi-Fi address: ' + self.describe(live.get('wifi', {}), saved.get('wifi')), 'wifi'))
        menu.items = items
        dns = live.get('dns') or []
        menu.message = self.note or ('DNS servers in use: ' + ', '.join(dns) if dns else
                                     'Ethernet is used first whenever its cable is plugged in.')
        menu.selection = min(menu.selection, len(items) - 1)

    def refresh_interface(self, menu):
        name, value = self.draft['name'], self.draft['value']
        menu.title = TITLES[name]
        static = value.get('mode') == 'static'
        dns = list(value.get('dns') or []) + ['', '']
        auto = 'Automatic' if not static else 'Not set'
        items = [('Addressing: ' + ('Manual (static)' if static else 'Automatic (DHCP)'), 'mode')]
        if static:
            items += [('IP address: ' + (value.get('address') or 'Not set'), 'address'),
                      ('Subnet mask: ' + (value.get('netmask') or 'Not set'), 'netmask'),
                      ('Gateway: ' + (value.get('gateway') or 'Not set'), 'gateway')]
        items += [('DNS server 1: ' + (dns[0] or (auto if not static else 'Use the gateway')), 'dns0'),
                  ('DNS server 2: ' + (dns[1] or 'None'), 'dns1'),
                  ('Save and apply', 'save')]
        menu.items = items
        menu.message = self.note or ('OK changes the selected setting. Nothing changes until Save and apply.'
                                     if not self.draft.get('changed') else 'Not saved yet: choose Save and apply.')
        menu.selection = min(menu.selection, len(items) - 1)

    def refresh_editor(self, menu):
        field, parts = self.editing['field'], self.editing['parts']
        menu.title = FIELDS[field].upper()
        menu.items = [(ip_text(parts), None)]
        menu.selection = 0
        hint = ('Leave empty for automatic DNS. ' if field.startswith('dns') else '')
        menu.message = self.note or hint + 'Number keys type, Right goes to the next part, Left deletes, OK keeps it.'

    # ---- Keys ----
    def command(self, menu, cmd):
        """Handle a key on the network pages. True when handled here."""
        if menu.page == 'net-edit':
            return self.edit_key(menu, cmd)
        if cmd != 'OK' or not menu.items:
            return False
        action = menu.items[menu.selection][1]
        self.note = ''
        if menu.page == 'network':
            if action in ('ethernet', 'wifi'):
                current = self.saved().get(action)
                current = dict(current) if isinstance(current, dict) else {'mode': 'dhcp', 'dns': []}
                self.draft = {'name': action, 'value': current, 'changed': False}
                menu.enter('net-iface')
            elif action == 'wifi-network':
                menu.enter('wifi')
            return True
        if menu.page == 'net-iface':
            value = self.draft['value']
            if action == 'mode':
                value['mode'] = 'dhcp' if value.get('mode') == 'static' else 'static'
                if value['mode'] == 'static':
                    self.prefill(value)
                self.draft['changed'] = True
            elif action in FIELDS:
                self.editing = {'field': action, 'parts': self.parts(self.field_value(value, action))}
                menu.enter('net-edit')
                return True
            elif action == 'save':
                self.save(menu)
            self.refresh(menu)
            return True
        return False

    def edit_key(self, menu, cmd):
        parts = self.editing['parts']
        self.note = ''
        if cmd in DIGITS:
            if not parts:
                parts.append('')
            if len(parts[-1]) >= 3:
                if len(parts) == 4:
                    return True
                parts.append('')
            if parts[-1] == '0':
                parts[-1] = ''     # no leading zeros
            parts[-1] += DIGITS[cmd]
            if len(parts[-1]) == 3 and int(parts[-1]) > 255:
                parts[-1] = parts[-1][:2]
                self.note = 'Each part is 0 to 255.'
            elif len(parts[-1]) == 3 and len(parts) < 4:
                parts.append('')
        elif cmd == 'RIGHT':
            if parts and parts[-1] and len(parts) < 4:
                parts.append('')
        elif cmd == 'LEFT':
            if parts and parts[-1]:
                parts[-1] = parts[-1][:-1]
            elif parts:
                parts.pop()
        elif cmd == 'OK':
            text = '.'.join(p for p in parts) if any(parts) else ''
            field = self.editing['field']
            if text and not re.fullmatch(r'\d{1,3}(\.\d{1,3}){3}', text):
                self.note = 'Type all four parts, like 192.168.1.20.'
            elif not text and not field.startswith('dns'):
                self.note = 'Type an address, or press Back to cancel.'
            else:
                self.set_field(self.draft['value'], field, text)
                self.draft['changed'] = True
                self.editing = None
                menu.back()
                self.refresh_interface(menu)
                return True
        elif cmd in ('UP', 'DOWN'):
            return True
        else:
            return False     # Back: cancel (the menu goes back a page)
        self.refresh_editor(menu)
        return True

    # ---- Helpers ----
    @staticmethod
    def parts(text):
        return [p for p in str(text or '').split('.')] if text else []

    @staticmethod
    def field_value(value, field):
        if field.startswith('dns'):
            dns = list(value.get('dns') or [])
            index = int(field[3])
            return dns[index] if index < len(dns) else ''
        return value.get(field) or ''

    @staticmethod
    def set_field(value, field, text):
        if field.startswith('dns'):
            dns = list(value.get('dns') or []) + ['', '']
            dns[int(field[3])] = text
            value['dns'] = [x for x in dns[:2] if x]
        else:
            value[field] = text

    def prefill(self, value):
        """Switching to static: start from the address the interface has now."""
        live = self.status().get(self.draft['name'], {})
        if not value.get('address') and live.get('address'):
            value['address'] = live['address']
        if not value.get('netmask') and live.get('prefix'):
            bits = (0xffffffff << (32 - int(live['prefix']))) & 0xffffffff
            value['netmask'] = '.'.join(str((bits >> s) & 255) for s in (24, 16, 8, 0))
        if not value.get('gateway') and live.get('gateway'):
            value['gateway'] = live['gateway']

    def save(self, menu):
        name = self.draft['name']
        settings = self.saved()
        settings = {k: settings.get(k) for k in ('ethernet', 'wifi') if isinstance(settings.get(k), dict)}
        value = dict(self.draft['value'])
        if value.get('mode') != 'static':
            value = {'mode': 'dhcp', 'dns': value.get('dns') or []}
        settings[name] = value
        reply = self.tool('set', data=json.dumps(settings))
        if not reply.get('ok'):
            self.note = str(reply.get('message') or 'The settings were not accepted')[:120]
            return
        self.draft['changed'] = False
        self.draft['value'] = dict((reply.get('settings') or {}).get(name) or value)
        if self.apply(name):
            self.note = ('Saved. %s is being set up again; this can take a minute. '
                         'If you are connected over SSH, reconnect at the new address.' % NAMES[name])
        else:
            self.note = 'Saved. The change applies after a restart.'
