import copy
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import frontend
from epg_settings import EPGSettings
import xmltv

FEED = b'''<?xml version="1.0"?><!DOCTYPE tv SYSTEM "xmltv.dtd"><tv>
<channel id="one"><display-name>Channel One</display-name></channel>
<channel id="two"><display-name>Channel Two</display-name></channel>
<programme channel="one" start="20261123000000 +1100" stop="20261123010000 +1100"><title>News</title></programme>
<programme channel="two" start="20261123000000 +1100" stop="20261123010000 +1100"><title>Film</title></programme></tv>'''


class API:
    def __init__(self):
        self.nodes = {'external': {'type': 'External', 'name': 'XMLTV', 'enabled': False, 'priority': 3},
                      'eit': {'type': 'Over-the-air', 'name': 'EIT: DVB Grabber', 'enabled': True, 'priority': 1},
                      'other': {'type': 'Over-the-air', 'name': 'EIT other', 'enabled': False, 'priority': 2}}
        self.channels = [{'uuid': 'a'*32, 'name': 'Channel One', 'enabled': True,
                          'epgauto': True, 'epggrab': ['existing-source']},
                         {'uuid': 'b'*32, 'name': 'Different name', 'enabled': True,
                          'epgauto': True, 'epggrab': []}]
        self.sources = []
        self.sent = []
        self.saves = []

    def call(self, path, params=None, post=False):
        if path == 'epggrab/module/list':
            return {'entries': [{'uuid': key} for key in self.nodes]}
        if path == 'idnode/load':
            return {'entries': [{'params': [{'id': k, 'value': v} for k, v in self.nodes[params['uuid']].items()]}]}
        if path == 'idnode/save':
            node = json.loads(params['node'])
            self.saves.append(node)
            target = next((c for c in self.channels + self.sources if c['uuid'] == node['uuid']), None)
            if target is None:
                target = self.nodes[node['uuid']]
            target.update(node)
            return {}
        raise AssertionError(path)

    def rows(self, path):
        return copy.deepcopy(self.channels if path == 'channel/grid' else self.sources)

    def send(self, tree, path):
        self.sent.append(tree)
        for channel in tree.findall('channel'):
            if not any(s['id'] == channel.get('id') for s in self.sources):
                self.sources.append({'uuid': 'source-' + channel.get('id'), 'id': channel.get('id'),
                                     'modid': 'xmltv', 'enabled': True, 'update': ['update_chname']})


class XMLTVTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = xmltv.Store(Path(self.temporary.name))
        self.api = API()
        self.worker = xmltv.Importer(self.api, self.store, retrieve=lambda *args: FEED, sender=self.api.send)

    def enable(self, mode='supplement', **values):
        config = dict(self.store.config(), mode=mode, url=xmltv.INDEX + 'all/epg.xml', **values)
        self.store.save(config)

    def test_index_includes_new_regions_and_rejects_other_links(self):
        with patch.object(xmltv, 'download', return_value=b'<a href="Known_Region/">K</a><a href="New_Region/">N</a><a href="../">up</a><a href="https://evil/">x</a><a href="epg.xml">x</a>'):
            self.assertEqual(xmltv.discover(), ['Known_Region', 'New_Region'])

    def test_plain_and_gzip_xmltv_and_external_dtd(self):
        for data in (FEED, gzip.compress(FEED)):
            tree, channels = xmltv.parse_feed(data)
            self.assertEqual(channels['one'], ['Channel One'])
            self.assertEqual(len(tree.findall('programme')), 2)

    def test_rejects_html_entities_empty_and_bomb_without_api_mutations(self):
        self.enable('only')
        for bad in (b'<html/>', b'<tv/>', b'<!DOCTYPE tv [<!ENTITY x "bad">]><tv/>', gzip.compress(b'x'*100)):
            with patch.object(xmltv, 'MAX_XML', 80):
                self.worker.retrieve = lambda *args: bad
                with self.assertRaises((ValueError, xmltv.ET.ParseError)):
                    self.worker.run_once()
            self.assertEqual(self.api.saves, [])

    def test_supplement_maps_only_exact_names_and_preserves_channel_metadata(self):
        self.enable()
        before = copy.deepcopy(self.api.channels)
        result = self.worker.run_once()
        self.assertEqual(result['mapped'], 1)
        self.assertTrue(self.api.nodes['eit']['enabled'])
        self.assertFalse(self.api.nodes['other']['enabled'])
        self.assertGreater(self.api.nodes['external']['priority'], 2)
        self.assertEqual(self.api.channels[0]['epggrab'], ['existing-source', 'source-one'])
        self.assertEqual(self.api.channels[1], before[1])
        self.assertEqual(self.api.sources[0]['update'], [])
        self.assertEqual([p.get('channel') for p in self.api.sent[-1].findall('programme')], ['one'])
        self.assertFalse(any('name' in c or 'icon' in c or 'number' in c for c in self.api.saves))

    def test_only_supplement_and_off_restore_original_settings_across_restart(self):
        before = copy.deepcopy(self.api.channels)
        self.enable('only')
        self.worker.run_once()
        self.assertFalse(self.api.nodes['eit']['enabled'])
        config = self.store.config()
        config['mode'] = 'supplement'
        self.store.save(config)
        # Even an offline feed must restore aerial updates when fallback is requested.
        self.worker.retrieve = lambda *args: (_ for _ in ()).throw(OSError('offline'))
        with self.assertRaises(OSError):
            self.worker.run_once()
        self.assertTrue(self.api.nodes['eit']['enabled'])
        config['mode'] = 'off'
        self.store.save(config)
        xmltv.Importer(self.api, self.store).run_once()
        self.assertEqual(self.api.channels, before)
        self.assertFalse(self.api.nodes['external']['enabled'])
        self.assertEqual(self.api.nodes['external']['priority'], 3)
        self.assertFalse(self.api.nodes['other']['enabled'])
        self.assertFalse(self.worker.journal.exists())

    def test_manual_mapping_and_unmapping(self):
        self.enable(mapping={'b'*32: 'two'})
        self.assertEqual(self.worker.run_once()['mapped'], 2)
        config = self.store.config()
        config['mapping']['b'*32] = ''
        self.store.save(config)
        self.assertEqual(self.worker.run_once()['mapped'], 1)
        self.assertTrue(self.api.channels[1]['epgauto'])
        self.assertEqual(self.api.channels[1]['epggrab'], [])

    def test_ambiguous_name_requires_mapping_and_populates_catalogue(self):
        self.enable()
        self.worker.retrieve = lambda *args: FEED.replace(b'Channel Two', b'Channel One')
        with self.assertRaisesRegex(ValueError, 'No matching'):
            self.worker.run_once()
        self.assertTrue((self.store.base/'xmltv-catalogue.json').exists())
        self.assertTrue(self.api.nodes['eit']['enabled'])

    def test_failed_socket_does_not_disable_aerial_modules_and_can_restore(self):
        self.enable('only')
        self.worker.sender = lambda *args: (_ for _ in ()).throw(OSError('socket'))
        with self.assertRaises(OSError):
            self.worker.run_once()
        self.assertTrue(self.api.nodes['eit']['enabled'])
        config = self.store.config()
        config['mode'] = 'off'
        self.store.save(config)
        self.worker.run_once()
        self.assertFalse(self.api.nodes['external']['enabled'])

    def test_excluding_last_channel_removes_previous_xmltv_assignment(self):
        before = copy.deepcopy(self.api.channels)
        self.enable('only')
        self.worker.run_once()
        config = self.store.config()
        config['mapping']['a'*32] = ''
        self.store.save(config)
        with self.assertRaisesRegex(ValueError, 'No matching'):
            self.worker.run_once()
        self.assertEqual(self.api.channels, before)
        self.assertTrue(self.api.nodes['eit']['enabled'])

    def test_remote_can_select_region_mode_interval_and_mapping_without_typing(self):
        menu = frontend.Menu(self.api)
        menu.epg_settings = EPGSettings(self.store)
        menu.enter('settings')
        menu.command('DOWN'); menu.command('OK')
        self.assertEqual(menu.page, 'epg-settings')
        menu.command('OK')
        self.assertEqual(menu.page, 'epg-feeds')
        menu.selection = [item[1] for item in menu.items].index('all')
        menu.command('OK')
        self.assertEqual(self.store.config()['url'], xmltv.INDEX + 'all/epg.xml')
        self.assertEqual(self.store.config()['mode'], 'off')
        menu.command('DOWN'); menu.command('OK')
        menu.command('DOWN'); menu.command('OK')
        self.assertEqual(self.store.config()['mode'], 'supplement')
        self.worker.run_once()
        menu.selection = 4; menu.command('OK')
        menu.selection = 1; menu.command('OK')
        self.assertEqual(menu.page, 'epg-source')
        menu.selection = [item[1] for item in menu.items].index('two')
        menu.command('OK')
        self.assertEqual(self.store.config()['mapping']['b'*32], 'two')

    def test_defaults_do_not_enable_network_epg_or_mutate_tvheadend(self):
        self.assertEqual(self.store.config()['mode'], 'off')
        self.worker.run_once()
        self.assertEqual(self.api.saves, [])


if __name__ == '__main__':
    unittest.main()
