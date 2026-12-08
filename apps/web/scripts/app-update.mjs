// Packs a native build (`npm run build:native`, in dist/) as a live update for the phone
// apps (src/liveUpdate.ts), served by the web server under /app-updates/:
//
//   app-updates/<version>.zip   the bundle (index.html at the top), never changes
//   app-updates/latest.json     { version, zip, sha256, shell, oldestApp, stores }
//
// `shell` is the native shell's fingerprint (scripts/native-inputs.mjs): an app installs the
// bundle only when its own shell matches, otherwise it keeps its bundle until the store
// update. `oldestApp` (app-updates.json, empty by default) is the oldest store version the
// server still works with; older apps ask to be updated from the store (`stores`: each
// store's page for the app). Set it only when a change can't keep older apps working.
//
//   node scripts/app-update.mjs <out-dir>        (after npm run build:native)
//
// Stdlib only.
import { createHash } from 'node:crypto'
import { mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { crc32, deflateRawSync } from 'node:zlib'
import { nativeShell } from './native-inputs.mjs'

const WEB = fileURLToPath(new URL('..', import.meta.url))

/** A zip of `files` ([name, bytes]), deflated, fixed dates so the same files give the same
 *  bytes (and the same checksum). */
export function zip(files) {
  const parts = []
  const central = []
  let offset = 0
  const DOS_TIME = 0
  const DOS_DATE = (1 << 5) | 1 // 1980-01-01
  for (const [name, data] of files) {
    const nameBytes = Buffer.from(name, 'utf8')
    const packed = deflateRawSync(data, { level: 9 })
    const crc = crc32(data)
    const local = Buffer.alloc(30)
    local.writeUInt32LE(0x04034b50, 0)
    local.writeUInt16LE(20, 4) // version needed
    local.writeUInt16LE(0x0800, 6) // names are UTF-8
    local.writeUInt16LE(8, 8) // deflate
    local.writeUInt16LE(DOS_TIME, 10)
    local.writeUInt16LE(DOS_DATE, 12)
    local.writeUInt32LE(crc, 14)
    local.writeUInt32LE(packed.length, 18)
    local.writeUInt32LE(data.length, 22)
    local.writeUInt16LE(nameBytes.length, 26)
    local.writeUInt16LE(0, 28)
    const entry = Buffer.alloc(46)
    entry.writeUInt32LE(0x02014b50, 0)
    entry.writeUInt16LE(20, 4) // made by
    entry.writeUInt16LE(20, 6)
    entry.writeUInt16LE(0x0800, 8)
    entry.writeUInt16LE(8, 10)
    entry.writeUInt16LE(DOS_TIME, 12)
    entry.writeUInt16LE(DOS_DATE, 14)
    entry.writeUInt32LE(crc, 16)
    entry.writeUInt32LE(packed.length, 20)
    entry.writeUInt32LE(data.length, 24)
    entry.writeUInt16LE(nameBytes.length, 28)
    entry.writeUInt32LE(offset, 42)
    parts.push(local, nameBytes, packed)
    central.push(entry, nameBytes)
    offset += local.length + nameBytes.length + packed.length
  }
  const centralBytes = Buffer.concat(central)
  const end = Buffer.alloc(22)
  end.writeUInt32LE(0x06054b50, 0)
  end.writeUInt16LE(files.length, 8)
  end.writeUInt16LE(files.length, 10)
  end.writeUInt32LE(centralBytes.length, 12)
  end.writeUInt32LE(offset, 16)
  return Buffer.concat([...parts, centralBytes, end])
}

function filesOf(dir) {
  const out = []
  const walk = (d) => {
    for (const name of readdirSync(d).sort()) {
      const path = join(d, name)
      if (statSync(path).isDirectory()) walk(path)
      else out.push([relative(dir, path).split(sep).join('/'), readFileSync(path)])
    }
  }
  walk(dir)
  return out
}

/** Writes <out>/app-updates/{<version>.zip,latest.json} from the native build in `dist`;
 *  returns the manifest. */
export function packUpdate({ dist, out, version, shell, oldestApp, stores }) {
  const files = filesOf(dist)
  if (!files.some(([name]) => name === 'index.html')) throw new Error(`${dist} has no index.html: run npm run build:native first`)
  const index = files.find(([name]) => name === 'index.html')[1].toString('utf8')
  // A web build (`npm run build`) talks to /api on its own server, which the phone app has
  // not got; its page also lacks the app's own content policy.
  if (!index.includes('http-equiv="Content-Security-Policy"')) throw new Error(`${dist} is a web build, not a native one: run npm run build:native`)
  const body = zip(files)
  const manifest = {
    version,
    zip: `${version}.zip`,
    sha256: createHash('sha256').update(body).digest('hex'),
    shell,
    oldestApp: oldestApp || null,
    stores: stores ?? {},
  }
  const dir = join(out, 'app-updates')
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, manifest.zip), body)
  writeFileSync(join(dir, 'latest.json'), JSON.stringify(manifest) + '\n')
  return manifest
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const out = process.argv[2]
  if (!out) {
    console.error('usage: node scripts/app-update.mjs <out-dir>')
    process.exit(2)
  }
  const version = readFileSync(join(WEB, '../../VERSION'), 'utf8').trim()
  const { oldestApp, stores } = JSON.parse(readFileSync(join(WEB, 'app-updates.json'), 'utf8'))
  const m = packUpdate({ dist: join(WEB, 'dist'), out, version, shell: nativeShell(), oldestApp, stores })
  console.log(`app update ${m.version} (shell ${m.shell}, ${m.sha256.slice(0, 12)}) -> ${join(out, 'app-updates')}`)
}
