"""Native update identities, selected payloads and fixed-version reinstalls."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import wup_update as u
class UpdateTests(unittest.TestCase):
 def test_shader_contract_tracks_generator_but_not_renderer_source(self):
  root = Path(__file__).resolve().parents[1]
  original = Path.read_bytes
  expected = u.shader_contract(root)

  def contract_with_edit(relative):
   def read(path):
    data = original(path)
    return data + b'\n// test edit\n' if path == root / relative else data

   with patch.object(Path, 'read_bytes', read):
    return u.shader_contract(root)

  self.assertEqual(contract_with_edit('port/wiiu/gx2_backend.cpp'), expected)
  self.assertNotEqual(contract_with_edit('port/wiiu/shadergen.cpp'), expected)

 def test_native_version_lookup_identity(self):
  self.assertEqual(u.native_base_id(0x000500003d7c0545,0x0004000000054500),0x000500001d054500)
  self.assertEqual(u.native_base_id(0x000500001d054500),0x000500001d054500)
  self.assertEqual(u.native_base_id(0x0005000010334455,0x0004000000030800),0x000500001d030800)
  for legacy in (0x000500003d7c0545,0x000500001d7c0545,0x0005000010334455):
   with self.assertRaisesRegex(ValueError,'legacy WUP'):u.native_base_id(legacy)
  for unrelated in (0x000500001018dc00,0x0005001010040100):
   with self.assertRaises(ValueError):u.native_base_id(unrelated,0x0004000000030800)
 def test_native_ids_keep_adjacent_games_distinct(self):
  ids=[u.native_base_id(0x000500003d000000,0x0004000000000000|(unique<<8)) for unique in range(0x10000)]
  self.assertEqual(len(set(ids)),0x10000)
  self.assertTrue(all(t&0xff==0 and ((t&0x0fffffff)|0x10000000)==(t&0xffffffff) for t in ids))
  self.assertEqual(ids[0x308],0x000500001d030800)
  # New 3DS-only games (Xenoblade Chronicles 3D: 000400000F700000): their own 1E range, still one ID per game
  self.assertEqual(u.native_base_id(0x000500003d0f7000,0x000400000f700000),0x000500001e700000)
  self.assertEqual(u.native_base_id(0x000500001e700000),0x000500001e700000)
  new3ds=[u.native_base_id(0x000500003d000000,0x0004000000000000|(unique<<8)) for unique in range(0xf0000,0x100000)]
  self.assertEqual(len(set(new3ds+ids)),0x20000)
  for program in (0x0004000001000000,0x000400000e000000,0x0004000010000000):
   with self.assertRaisesRegex(ValueError,'refusing to truncate'):u.native_base_id(0x000500003d000000,program)
  self.assertNotEqual(ids[0x308],ids[0x309])
  for program in (0x0004000001000000,0x0004000000030801,0x0004000e00030800):
   with self.assertRaises(ValueError):u.native_base_id(0x000500003d000308,program)
 def test_fixed_version_ignores_clock_and_build_count(self):
  dates=[datetime(2000,1,1,tzinfo=timezone.utc),datetime(2026,11,27,tzinfo=timezone.utc),datetime(2200,1,1,tzinfo=timezone.utc)]
  for date in dates:
   for _ in range(5):self.assertEqual(u.update_build_info(date)[0],1)
  with self.assertRaises(ValueError):u.update_build_info(dates[0].replace(tzinfo=None))

 def fixture(self, root, inputs=None, base_id=0x000500001d054500):
  base=root/'base'
  for folder in ('code','meta','content'): (base/folder).mkdir(parents=True)
  (base/'code/app.xml').write_text(f'<app><title_id type="hexBinary">{base_id:016X}</title_id><title_version type="hexBinary">0000</title_version><group_id type="hexBinary">00003344</group_id><os_version type="hexBinary">000500101000400A</os_version><app_type type="hexBinary">80000000</app_type></app>')
  (base/'meta/meta.xml').write_text(f'<menu><title_id type="hexBinary">{base_id:016X}</title_id><title_version>0</title_version></menu>')
  (base/'code/game.rpx').write_bytes(b'updated executable')
  (base/'code/cos.xml').write_text('<app/>')
  for name in ('bootMovie.h264','bootLogoTex.tga','iconTex.tga'): (base/'meta'/name).write_bytes(b'synthetic art')
  for name in ('code.bin','exheader.bin','romfs.bin',*u.SHADER_FILES): (base/'content'/name).write_bytes(name.encode())
  (base/'content/language.txt').write_text('1\n')
  (base/'content/no_menu').touch()
  (base/'content/menu_shortcut.txt').write_text('L+R\n')
  manifest=root/'base.base.json'
  u.remember_base(manifest,base,base_id,inputs=inputs,contract='a'*64)
  embedded=base/'content'/u.EMBEDDED_BASE_MANIFEST
  self.assertEqual(embedded.read_bytes(),manifest.read_bytes())
  recovered=u.read_manifest(embedded,base_id)
  self.assertNotIn(u.EMBEDDED_BASE_MANIFEST,recovered['content'])
  return base,manifest

 def test_mk7_update_adds_hints_to_old_base_and_reuses_rom(self):
  import json
  with tempfile.TemporaryDirectory() as d:
   root = Path(d)
   base, manifest = self.fixture(root, base_id=u.MK7_US_BASE)
   rom = base/'content/romfs.bin'
   original = rom.read_bytes()
   out = root/'update'

   from mk7_romfs_hints import write_hints
   with patch('mk7_romfs_hints.write_hints', wraps=write_hints) as writer:
    u.make_update(base, out, 'binary', base_manifest=manifest, contract='a'*64)
    self.assertEqual(writer.call_count, 1)
    self.assertEqual((out/'content/course-music-ranges.txt').read_bytes(), b'\n')
    self.assertTrue((out/'content/per-file-read-ahead').is_file())
    self.assertFalse((out/'content/romfs.bin').exists())
    links = json.loads((out/'.3dii-base-links.json').read_text())['files']
    self.assertEqual(links['romfs.bin'], len(original))
    self.assertNotIn('course-music-ranges.txt', links)
    self.assertNotIn('per-file-read-ahead', links)
    rom.write_bytes(b'a different ROM')
    with self.assertRaisesRegex(ValueError, 'romfs.bin'):
     u.make_update(base, root/'wrong-update', 'binary', base_manifest=manifest, contract='a'*64)
    self.assertEqual(writer.call_count, 1)

 def test_update_can_recover_art_missing_from_installed_base(self):
  with tempfile.TemporaryDirectory() as d:
   root = Path(d)
   base, manifest = self.fixture(root)
   banner = base/'content/exefs_banner.bin'
   banner.write_bytes(b'CBMD artwork')
   out = root/'art-update'
   u.make_update(base, out, 'binary', base_manifest=manifest, contract='a'*64)
   self.assertEqual((out/'content'/banner.name).read_bytes(), banner.read_bytes())
   u.remember_base(manifest, base, 0x000500001d054500, contract='a'*64)
   banner.write_bytes(b'changed artwork')
   with self.assertRaisesRegex(ValueError, 'exefs_banner.bin'):
    u.make_update(base, root/'changed-art', 'binary', base_manifest=manifest, contract='a'*64)

 def test_update_payload_settings_links_and_roundtrip(self):
  import json,subprocess
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);base,manifest=self.fixture(root)
   (base/'content/menu_enabled.txt').write_bytes(b'1\n')
   (base/'content/menu_shortcut.txt').write_text('ZR+R\n')
   (base/'content/language.txt').write_text('2\n')
   for parts in u.PARTS:
    out=root/parts
    info=u.make_update(base,out,parts,base_manifest=manifest,contract='a'*64)
    self.assertEqual(ET.parse(out/'code/app.xml').findtext('title_id'),'0005000E1D054500')
    self.assertEqual(ET.parse(out/'meta/meta.xml').findtext('title_id'),'000500001D054500')
    self.assertEqual(info['version'],1)
    for name in ('language.txt','menu_enabled.txt','menu_shortcut.txt'):
     self.assertEqual((out/'content'/name).read_bytes(),(base/'content'/name).read_bytes())
    self.assertFalse((out/'content/romfs.bin').exists())
    self.assertFalse((out/'content/no_menu').exists())
    links=json.loads((out/'.3dii-base-links.json').read_text())['files']
    self.assertEqual(links[u.BASE_MARKER],65)
    self.assertEqual(links[u.BASE_BUILD_TIME],(base/'content'/u.BASE_BUILD_TIME).stat().st_size)
    self.assertNotIn('language.txt',links)
    self.assertNotIn('menu_shortcut.txt',links)
    self.assertNotIn('no_menu',links)
    self.assertEqual('shaders.gsh' in links, parts!='both')
    self.assertEqual((out/'content/shaders.gsh').exists(), parts=='both')
    self.assertEqual((out/'content'/u.UPDATE_MARKER).read_bytes(),(base/'content'/u.BASE_MARKER).read_bytes())
    self.assertEqual(len((out/'content'/u.UPDATE_MARKER).read_bytes()),65)
    self.assertEqual((out/'content/menu_enabled.txt').read_bytes(),b'1\n')
    result=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'phase0/tools/pack_wup.py'),str(out),str(root/(parts+'-wup'))],input='00'*16+'\n',text=True,capture_output=True)
    self.assertEqual(result.returncode,0,result.stderr)
    self.assertIn('round trip verified',result.stdout)
    u.make_update(base,out,parts,base_manifest=manifest,contract='a'*64)

 def test_sd_shader_update_keeps_factory_module_and_execution_mode(self):
  import json
  import shutil
  with tempfile.TemporaryDirectory() as d:
   root = Path(d)
   base, manifest = self.fixture(root)
   factory = base/'content/converter-factory.rpl'
   factory.write_bytes(b'checkpoint module')
   archive = '0004009b00013302.romfs'
   (base/'content'/archive).write_bytes(b'original firmware archive')
   (base/'content'/'exefs_icon.bin').write_bytes(b'original icon')
   for name in u.SHADER_FILES:
    (base/'content'/name).unlink(missing_ok=True)
   record = u.remember_base(manifest, base, 0x000500001d054500, contract='a'*64, execution_mode='resumable')
   source = root/'new-runtime'
   shutil.copytree(base, source)
   (source/'content'/factory.name).unlink()
   (source/'content'/archive).unlink()
   (source/'content'/'manual.romfs').write_bytes(b'new local manual')
   (source/'content'/'exefs_icon.bin').write_bytes(b'generated icon')
   for name in u.SHADER_FILES:
    (source/'content'/name).write_bytes(b'new shader compiled for the SD inbox')
   out = root/'update'
   u.make_update(source, out, 'binary-sd', base_manifest=manifest, contract='b'*64)
   links = json.loads((out/'.3dii-base-links.json').read_text())['files']
   self.assertEqual(links[factory.name], factory.stat().st_size)
   self.assertEqual(links[archive], (base/'content'/archive).stat().st_size)
   self.assertFalse((out/'content'/'manual.romfs').exists())
   self.assertEqual(links['exefs_icon.bin'], len(b'original icon'))
   self.assertEqual(u.read_manifest(manifest, 0x000500001d054500)['execution_mode'], 'resumable')
   self.assertEqual(record['identity'], (out/'content'/u.UPDATE_MARKER).read_text().strip())
   self.assertFalse(any((out/'content'/name).exists() for name in u.SHADER_FILES))
   binary = root/'binary-update'
   for name in u.SHADER_FILES:
    (source/'content'/name).unlink(missing_ok=True)
   with self.assertRaisesRegex(ValueError, 'Shader code changed'):
    u.make_update(source, binary, 'binary', base_manifest=manifest, contract='b'*64)
   u.make_update(source, binary, 'binary', base_manifest=manifest, contract='b'*64, shared_shaders_verified=True)
   self.assertFalse(any((binary/'content'/name).exists() for name in u.SHADER_FILES))
   self.assertIn(factory.name, json.loads((binary/'.3dii-base-links.json').read_text())['files'])

 def test_shader_receipt_requires_matching_inputs_and_complete_pack(self):
  inputs, hashes, contract, namespace = {'program_id': '0004000000055F00'}, {'code.bin': 'c'}, 'contract', 'namespace'
  active = dict(format=1, kind='shaders', inputs=inputs, program_sha256=hashes, shader_contract=contract,
                library_namespace=namespace,
                files={name: dict(size=1, sha256='a'*64)
                       for name in ('shaders.gsh', 'shaders.idx', 'fallback-shaders.bin')})
  receipt = dict(format=1, active=active)
  self.assertTrue(u.matches_shader_receipt(receipt, inputs, hashes, contract, namespace))
  self.assertFalse(u.matches_shader_receipt(receipt, inputs, hashes, 'old', namespace))
  self.assertFalse(u.matches_shader_receipt(receipt, inputs, {'code.bin': 'other'}, contract, namespace))
  del active['files']['fallback-shaders.bin']
  self.assertFalse(u.matches_shader_receipt(receipt, inputs, hashes, contract, namespace))

 def test_native_base_reinstall_changes_content_ids(self):
  import subprocess
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);base,manifest=self.fixture(root)
   def pack():
    result=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/'phase0/tools/pack_wup.py'),str(base),str(root/'wup')],input='00'*16+'\n',capture_output=True,text=True)
    self.assertEqual(result.returncode,0,result.stderr)
    return {p.name for p in (root/'wup').glob('*.app')}
   old=pack()
   (base/'content/new-data.bin').write_bytes(b'a changed full base')
   u.remember_base(manifest,base,0x000500001d054500,contract='a'*64)
   self.assertNotEqual(old,pack())

 def test_binary_update_installs_distinct_managed_save_assets_over_legacy_base(self):
  import json
  from make_game_title import write_shared_save_metadata

  with tempfile.TemporaryDirectory() as directory:
   root = Path(directory)
   base, manifest = self.fixture(root)
   content = base / 'content'
   write_shared_save_metadata(content)
   parent = content / '3ds2u-shared-saves'
   (parent / '3df3c800').rename(parent / '3df3c704')
   old_meta = parent / '3df3c704/meta.xml'
   old_meta.write_text(old_meta.read_text().replace('3DF3C800', '3DF3C704'))
   u.remember_base(manifest, base, 0x000500001d054500, contract='a'*64)
   write_shared_save_metadata(content)

   update = root / 'update'
   u.make_update(base, update, 'binary', base_manifest=manifest, contract='a'*64)
   links = json.loads((update / '.3dii-base-links.json').read_text())['files']
   self.assertIn('3ds2u-shared-saves/3df3c704/meta.xml', links)
   self.assertIn('shaders.gsh', links)
   self.assertIn('romfs.bin', links)
   for title in ('3df3c703', '3df3c800'):
    folder = f'3ds2u-shared-saves/{title}'
    installed = update / 'content' / folder
    self.assertEqual(ET.parse(installed / 'meta.xml').findtext('title_id'), '00050000' + title.upper())
    self.assertEqual((installed / 'iconTex.tga').stat().st_size, 65580)
    self.assertNotIn(folder + '/meta.xml', links)

   broken_update = root / 'broken-update'
   wrong_meta = parent / '3df3c800/meta.xml'
   original_meta = wrong_meta.read_bytes()
   wrong_meta.write_bytes(original_meta.replace(b'3DF3C800', b'3DF3C704'))
   with self.assertRaisesRegex(ValueError, 'title ID does not match'):
    u.make_update(base, broken_update, 'binary', base_manifest=manifest, contract='a'*64)
   wrong_meta.write_bytes(original_meta)
   icon = parent / '3df3c800/iconTex.tga'
   icon.write_bytes(b'truncated')
   with self.assertRaisesRegex(ValueError, 'Invalid managed-save icon'):
    u.make_update(base, broken_update, 'binary', base_manifest=manifest, contract='a'*64)
   icon.unlink()
   with self.assertRaisesRegex(ValueError, 'missing managed-save metadata'):
    u.make_update(base, broken_update, 'binary', base_manifest=manifest, contract='a'*64)
   self.assertFalse(broken_update.exists())

 def test_settings_clear_old_presence_flags_and_shortcuts(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);base,manifest=self.fixture(root)
   (base/'content/no_menu').unlink()
   (base/'content/menu_enabled.txt').write_bytes(b'1\r\n')
   (base/'content/menu_shortcut.txt').unlink()
   u.make_update(base,root/'update','binary',base_manifest=manifest,contract='a'*64)
   self.assertEqual((root/'update/content/menu_enabled.txt').read_text(),'1\n')
   self.assertEqual((root/'update/content/menu_shortcut.txt').read_text(),'\n')
   (base/'content/no_menu').touch()
   (base/'content/menu_enabled.txt').write_bytes(b'0\r\n')
   u.make_update(base,root/'update','binary',base_manifest=manifest,contract='a'*64)
   self.assertEqual((root/'update/content/menu_enabled.txt').read_text(),'0\n')

 def test_changed_assets_updates_dlc_and_shaders_rejected_before_output(self):
  import json
  inputs={'program_id':'0004000000054500','update':{'version':3},'dlc':{'version':2}}
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);base,manifest=self.fixture(root,inputs)
   for name in ('code.bin','romfs.bin','exheader.bin'):
    file=base/'content'/name;original=file.read_bytes();file.write_bytes(b'different modded data')
    with self.assertRaisesRegex(ValueError,'assets differ'):
     u.make_update(base,root/'bad','both',base_manifest=manifest,inputs=inputs,contract='a'*64)
    self.assertFalse((root/'bad').exists());file.write_bytes(original)
   for changed in ({**inputs,'update':None},{**inputs,'dlc':{'version':3}}):
    with self.assertRaisesRegex(ValueError,'selection differs'):
     u.make_update(base,root/'bad','both',base_manifest=manifest,inputs=changed)
   with self.assertRaisesRegex(ValueError,'Shader code changed'):
    u.make_update(base,root/'bad','binary',base_manifest=manifest,contract='b'*64)
   u.make_update(base,root/'both','both',base_manifest=manifest,contract='b'*64)
   # Binary-only reuses the actual base shader sizes without compiling any.
   for name in u.SHADER_FILES: (base/'content'/name).unlink()
   u.make_update(base,root/'binary','binary',base_manifest=manifest,contract='a'*64)
   self.assertFalse((root/'binary/content/shaders.gsh').exists())

 def test_manifest_rejection_and_shader_contract(self):
  import json
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);base,manifest=self.fixture(root)
   with self.assertRaisesRegex(ValueError,'matching'):
    u.read_manifest(manifest,0x000500001d030800)
   info=json.loads(manifest.read_text());info['content']['romfs.bin']['size']+=1
   manifest.write_text(json.dumps(info))
   with self.assertRaises(ValueError):u.read_manifest(manifest,0x000500001d054500)
   manifest.write_text(json.dumps({'base_title_id':'000500001D054500','files':{'shaders.gsh':1,'shaders.idx':1}}))
   with self.assertRaisesRegex(ValueError,'Older shader-size'):u.read_manifest(manifest,0x000500001d054500)
  self.assertEqual(len(u.shader_contract()),64)

if __name__=='__main__': unittest.main()
