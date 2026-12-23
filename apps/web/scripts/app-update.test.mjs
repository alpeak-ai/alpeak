// node --test scripts/*.test.mjs   (CI: the web job)
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { inflateRawSync } from 'node:zlib'
import { createHash } from 'node:crypto'
import { packUpdate, zip } from './app-update.mjs'
import { nativePackages, nativeShell } from './native-inputs.mjs'

/** Every file of a zip, read back through its central directory. */
function unzip(buf) {
  const end = buf.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]))
  const count = buf.readUInt16LE(end + 10)
  let at = buf.readUInt32LE(end + 16)
  const out = {}
  for (let i = 0; i < count; i++) {
    assert.equal(buf.readUInt32LE(at), 0x02014b50)
    const size = buf.readUInt32LE(at + 20)
    const nameLen = buf.readUInt16LE(at + 28)
    const local = buf.readUInt32LE(at + 42)
    const name = buf.subarray(at + 46, at + 46 + nameLen).toString('utf8')
    const dataAt = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28)
    out[name] = inflateRawSync(buf.subarray(dataAt, dataAt + size))
    at += 46 + nameLen
  }
  return out
}

test('a zip holds every file, byte for byte, the same bytes every time', () => {
  const files = [['index.html', Buffer.from('<html></html>')], ['assets/é.js', Buffer.alloc(5000, 7)]]
  const a = zip(files)
  assert.deepEqual(a, zip(files))
  const back = unzip(a)
  assert.deepEqual(Object.keys(back), ['index.html', 'assets/é.js'])
  assert.deepEqual(back['assets/é.js'], files[1][1])
})

function nativeDist() {
  const dist = mkdtempSync(join(tmpdir(), 'dist-'))
  mkdirSync(join(dist, 'assets'))
  writeFileSync(join(dist, 'index.html'), '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'">')
  writeFileSync(join(dist, 'assets', 'app.js'), 'console.log(1)')
  return dist
}

test('the update is the build zipped, with its checksum and shell', () => {
  const out = mkdtempSync(join(tmpdir(), 'out-'))
  const m = packUpdate({ dist: nativeDist(), out, version: '1.2.3', shell: 'abc', oldestApp: '', stores: { android: 'https://play' } })
  assert.deepEqual(JSON.parse(readFileSync(join(out, 'app-updates/latest.json'), 'utf8')), m)
  assert.equal(m.zip, '1.2.3.zip')
  assert.equal(m.oldestApp, null)
  const body = readFileSync(join(out, 'app-updates/1.2.3.zip'))
  assert.equal(m.sha256, createHash('sha256').update(body).digest('hex'))
  assert.deepEqual(Object.keys(unzip(body)).sort(), ['assets/app.js', 'index.html'])
})

test('a web build is refused: it would talk to an /api the phone has not got', () => {
  const dist = nativeDist()
  writeFileSync(join(dist, 'index.html'), '<html></html>')
  assert.throws(() => packUpdate({ dist, out: mkdtempSync(join(tmpdir(), 'out-')), version: '1', shell: 'x' }), /web build/)
})

test('the native shell has a stable fingerprint', () => {
  assert.match(nativeShell(), /^[0-9a-f]{16}$/)
  assert.equal(nativeShell(), nativeShell())
})

test("a hosted build's Firebase config doesn't change the shell", () => {
  const file = new URL('../android/app/google-services.json', import.meta.url)
  assert.ok(!existsSync(file), 'google-services.json is not kept in the repository')
  const before = nativeShell()
  writeFileSync(file, '{"project_info":{}}')
  try {
    assert.equal(nativeShell(), before)
  } finally {
    rmSync(file)
  }
})

test("a hosted build's own plugin, a dev dependency, doesn't change the shell", () => {
  const web = mkdtempSync(join(tmpdir(), 'web-'))
  for (const name of ['shared', 'own']) {
    mkdirSync(join(web, 'node_modules', name), { recursive: true })
    writeFileSync(join(web, 'node_modules', name, 'package.json'), JSON.stringify({ version: '1.0.0', capacitor: {} }))
  }
  writeFileSync(join(web, 'package.json'), JSON.stringify({ dependencies: { shared: '1' }, devDependencies: { own: '1' } }))
  assert.deepEqual(nativePackages(web), ['shared@1.0.0'])
})
