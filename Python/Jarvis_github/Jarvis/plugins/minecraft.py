import json
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time

BOT_NAME = "Jarvis"
MC_VERSION = ""
WORK_DIR = os.path.join(os.path.expanduser("~"), ".jarvis_minecraft")
MC = r"(?:minecraft|mine\s?craft|maincraft|mein\s?craft|mine\s?kraft|minekraft|mainkraft)"

MC_AUTH = ""
IDLE_SEKUNDEN = 60

_st = {"proc": None, "ready": False, "queue": [], "lock": threading.Lock(), "jarvis": None, "last": None}

PLAN_SYSTEM = """You translate a spoken German Minecraft command into bot actions. Reply with ONLY JSON:
{"steps":[ {...}, {...} ]}   (max 6 steps, executed one after another)
Each step is one of:
{"cmd":"collect","target":"<block>","count":N}   gather blocks (mines them and picks up the drops)
{"cmd":"attack","target":"<mob>"}                 "monster" = any hostile mob, or a name like zombie, cow, pig
{"cmd":"give","item":"<item>","count":N}          drop items in front of the player
{"cmd":"craft","item":"<item>","count":N}         craft an item (direct recipes only)
{"cmd":"build","shape":"hut|tower|wall","size":N,"material":"<item or empty>"}
{"cmd":"come"} {"cmd":"follow"} {"cmd":"stop"} {"cmd":"inventory"} {"cmd":"status"}
{"cmd":"chat","msg":"..."}
{"cmd":"cave"} (search a cave)  {"cmd":"likes"} (tell what you like to do)  {"cmd":"autonomy","on":true|false} (play on your own / wait for orders)
{"cmd":"feedback","good":true|false} (player praises or scolds your last action)
{"cmd":"guard"} (protect the player)  {"cmd":"gear"} (equip armor/weapon, say what is missing)  {"cmd":"eat"}
{"cmd":"equip","item":"schwert|axt|spitzhacke|schaufel|schild"}
Use English Minecraft ids. Hints: Holz/Baum/Baumstamm = "log" (any wood), Stein/Bruchstein = "cobblestone",
Erde = "dirt", Sand = "sand", Kies = "gravel", Kohle = "coal_ore", Eisen/Eisenerz = "iron_ore", Gold = "gold_ore",
Diamant = "diamond_ore", Kupfer = "copper_ore", Bretter = "planks", Stöcke = "stick", Werkbank = "crafting_table",
Fackel = "torch", Schwert = "wooden_sword", Spitzhacke = "wooden_pickaxe". Haus/Hütte/Unterschlupf = shape "hut"
(size 5), Turm = "tower", Mauer = "wall". If the sentence is unclear reply {"steps":[]}."""

BOT_JS = r'''
const mineflayer = require('mineflayer')
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder')
const { Vec3 } = require('vec3')

const [host, port, username, version] = process.argv.slice(2)
const out = (o) => process.stdout.write(JSON.stringify(o) + '\n')
const log = (msg) => out({ type: 'log', msg })

const botOpts = { host, port: parseInt(port), username, version: version || false, hideErrors: true }
if (process.env.JARVIS_MC_AUTH === 'microsoft') {
  botOpts.auth = 'microsoft'
  botOpts.profilesFolder = process.env.JARVIS_MC_AUTHDIR || undefined
  botOpts.onMsaCode = (d) => out({ type: 'msa', url: d.verification_uri, code: d.user_code })
}
const bot = mineflayer.createBot(botOpts)
bot.loadPlugin(pathfinder)

let mcData, moves, ownerName = null, taskId = 0, busy = false

const HOSTILE_HINT = ['zombie', 'skeleton', 'creeper', 'spider', 'enderman', 'witch', 'pillager', 'husk',
  'drowned', 'stray', 'slime', 'phantom', 'blaze', 'ghast', 'piglin', 'vindicator', 'warden']
const BUILD_OK = /(cobblestone|stone|dirt|planks|_log|sandstone|bricks|deepslate|andesite|diorite|granite|sand|gravel|netherrack|terracotta|wool|glass)$/
const SWORDS = ['netherite_sword', 'diamond_sword', 'iron_sword', 'stone_sword', 'golden_sword', 'wooden_sword']

let lookIdleTimer = 0, lastLookAt = null, lookTarget = null
let moveJitter = { x: 0, z: 0 }, strafeDir = 1, lastStrafe = 0
const LOOK_DIST = 16
const JITTER_CHANCE = 0.02
const STRAFE_INTERVAL = 800 + Math.random() * 1200

function naturalSleep(baseMs, variance = 0.3) {
  const v = baseMs * variance
  return baseMs + (Math.random() - 0.5) * 2 * v
}

function maybeJump() {
  if (Math.random() < 0.008 && bot.entity.onGround) {
    bot.setControlState('jump', true)
    setTimeout(() => bot.setControlState('jump', false), 50 + Math.random() * 100)
  }
}

function updateLookAround() {
  if (!bot.entity || fighting || guardOn || followOn || hunting || autoBusy) return
  const now = Date.now()
  if (now - lookIdleTimer > 3000 + Math.random() * 5000) {
    lookIdleTimer = now
    const entities = Object.values(bot.entities).filter(e =>
      e && e.position && e.type === 'player' && e.username !== bot.username &&
      e.position.distanceTo(bot.entity.position) < LOOK_DIST
    )
    if (entities.length && Math.random() < 0.6) {
      lookTarget = entities[Math.floor(Math.random() * entities.length)]
      lastLookAt = now
    } else if (Math.random() < 0.4) {
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
      const pitch = (Math.random() - 0.5) * 0.8
      bot.look(yaw, pitch, true)
      lastLookAt = now
    }
  }
  if (lookTarget && lookTarget.isValid && lookTarget.position) {
    if (now - lastLookAt > 2000 + Math.random() * 2000 || lookTarget.position.distanceTo(bot.entity.position) > LOOK_DIST) {
      lookTarget = null
    } else {
      bot.lookAt(lookTarget.position.offset(0, 1.6, 0), true)
    }
  }
}

function addMovementJitter() {
  if (!bot.entity || fighting || guardOn || followOn || hunting || autoBusy) return
  if (bot.pathfinder.isMoving()) {
    const now = Date.now()
    if (now - lastStrafe > STRAFE_INTERVAL) {
      lastStrafe = now
      strafeDir *= -1
      const yaw = bot.entity.yaw + (strafeDir > 0 ? Math.PI / 2 : -Math.PI / 2)
      bot.setControlState('forward', true)
      bot.setControlState('left', strafeDir > 0)
      bot.setControlState('right', strafeDir < 0)
      setTimeout(() => {
        bot.setControlState('left', false)
        bot.setControlState('right', false)
      }, 100 + Math.random() * 200)
    }
  }
  maybeJump()
}

setInterval(() => { try { updateLookAround(); addMovementJitter() } catch (e) { } }, 200)

bot.once('spawn', () => {
  mcData = require('minecraft-data')(bot.version)
  moves = new Movements(bot)
  moves.canDig = false
  bot.pathfinder.setMovements(moves)
  const others = Object.keys(bot.players).filter((n) => n !== bot.username)
  if (others.length) ownerName = others[0]
  out({ type: 'spawn', version: bot.version, owner: ownerName })
  equipArmor()
})
bot.on('playerJoined', (p) => { if (!ownerName && p.username !== bot.username) ownerName = p.username })
bot.on('kicked', (r) => out({ type: 'end', msg: 'rausgeworfen: ' + String(r).slice(0, 200) }))
bot.on('end', (r) => { out({ type: 'end', msg: 'Verbindung beendet (' + r + ')' }); setTimeout(() => process.exit(0), 200) })
bot.on('error', (e) => log('Fehler: ' + e.message))
bot.on('death', () => out({ type: 'event', msg: 'Ich bin gestorben.' }))
bot.on('health', () => { if (bot.food !== undefined && bot.food <= 14 && !eating) eatNow(); if (bot.health > 0 && bot.health <= 6) out({ type: 'event', msg: 'Ich habe nur noch wenig Leben.' }) })
bot.on('playerCollect', (who) => { if (who === bot.entity) setTimeout(() => { equipArmor(); if (fighting || guardOn) equipWeapon() }, 400) })
bot.on('chat', (user, msg) => { if (user !== bot.username) out({ type: 'chat', user, msg }) })

function owner() {
  if (!ownerName) {
    const n = Object.keys(bot.players).find((x) => x !== bot.username)
    if (n) ownerName = n
  }
  const p = ownerName && bot.players[ownerName]
  if (p && p.entity) return p.entity
  const e = bot.nearestEntity((x) => x.type === 'player' && x.username !== bot.username && (!ownerName || x.username === ownerName))
  if (e && !ownerName) ownerName = e.username
  return e || null
}
function check(id) { if (id !== taskId) throw new Error('abgebrochen') }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function stopAll() {
  taskId++
  guardOn = false; followOn = false; guardTarget = null
  try { bot.pathfinder.setGoal(null) } catch (e) {   }
  try { bot.stopDigging() } catch (e) {   }
  try { bot.clearControlStates() } catch (e) {   }
}

function blockIds(spec) {
  spec = String(spec).toLowerCase().replace(/ /g, '_')
  const all = Object.values(mcData.blocksByName)
  if (['log', 'logs', 'wood', 'holz', 'baum', 'baumstamm'].includes(spec)) return all.filter((b) => b.name.endsWith('_log')).map((b) => b.id)
  if (mcData.blocksByName[spec]) {
    const ids = [mcData.blocksByName[spec].id]
    if (spec.endsWith('_ore')) { const d = mcData.blocksByName['deepslate_' + spec]; if (d) ids.push(d.id) }
    return ids
  }
  return all.filter((b) => b.name.includes(spec)).map((b) => b.id)
}
function findItems(spec) {
  spec = String(spec).toLowerCase().replace(/ /g, '_')
  const inv = bot.inventory.items()
  const exact = inv.filter((i) => i.name === spec)
  if (exact.length) return exact
  if (['planks', 'bretter', 'holz'].includes(spec)) return inv.filter((i) => i.name.endsWith('_planks'))
  return inv.filter((i) => i.name.includes(spec))
}
function itemByName(spec) {
  spec = String(spec).toLowerCase().replace(/ /g, '_')
  if (mcData.itemsByName[spec]) return mcData.itemsByName[spec]
  if (spec === 'planks') return mcData.itemsByName.oak_planks
  const c = Object.values(mcData.itemsByName).filter((i) => i.name.includes(spec))
  return c.length ? c.sort((a, b) => a.name.length - b.name.length)[0] : null
}
let fighting = false, lastFight = 0, guardOn = false, followOn = false, hunting = false, eating = false, warnedGear = 0, guardTarget = null
let movePauseTimer = 0, lastMoveJitter = 0

function maybePauseMovement() {
  const now = Date.now()
  if (now - movePauseTimer > 8000 + Math.random() * 12000 && Math.random() < 0.15) {
    movePauseTimer = now
    bot.setControlState('forward', false)
    return 200 + Math.random() * 800
  }
  return 0
}

function addMovementJitter() {
  if (!bot.entity || bot.pathfinder.isMoving()) {
    const now = Date.now()
    if (now - lastMoveJitter > 3000 + Math.random() * 5000) {
      lastMoveJitter = now
      if (Math.random() < 0.1 && bot.entity.onGround) {
        const dir = Math.random() > 0.5 ? 1 : -1
        bot.setControlState('left', dir > 0)
        bot.setControlState('right', dir < 0)
        setTimeout(() => {
          bot.setControlState('left', false)
          bot.setControlState('right', false)
        }, 100 + Math.random() * 200)
      }
      if (Math.random() < 0.05) {
        bot.setControlState('jump', true)
        setTimeout(() => bot.setControlState('jump', false), 50 + Math.random() * 100)
      }
      if (Math.random() < 0.02 && bot.entity.onGround) {
        bot.setControlState('sneak', true)
        setTimeout(() => bot.setControlState('sneak', false), 500 + Math.random() * 1000)
      }
      if (Math.random() < 0.15) {
        const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 0.8
        const lookPitch = (Math.random() - 0.5) * 0.4
        bot.look(lookYaw, lookPitch, true)
      }
    }
  }
}

async function go(goal) {
  const my = taskId
  for (let k = 0; k < 5; k++) {
    while (fighting && my === taskId) await sleep(250)
    if (my !== taskId) throw new Error('abgebrochen')
    try {
      const pauseMs = maybePauseMovement()
      if (pauseMs > 0) await sleep(pauseMs)

      if (bot.entity && !bot.pathfinder.isMoving() && Math.random() < 0.3) {
        const targetPos = goal.goal?.position || (goal.goal?.x ? new Vec3(goal.goal.x, goal.goal.y, goal.goal.z) : null)
        if (targetPos) {
          const lookYaw = targetPos.yawTo(bot.entity.position) + (Math.random() - 0.5) * 0.3
          bot.look(lookYaw, (Math.random() - 0.5) * 0.2, true)
          await sleep(100 + Math.random() * 300)
        }
      }

      await bot.pathfinder.goto(goal)
      return
    } catch (e) {
      if (my !== taskId) throw new Error('abgebrochen')
      if (fighting || Date.now() - lastFight < 2500) { await sleep(400); continue }
      throw e
    }
  }
  throw new Error('Weg ist blockiert')
}

async function equipBest(block) {
  try {
    const tool = bot.pathfinder.bestHarvestTool(block)
    if (tool) await bot.equip(tool, 'hand')
  } catch (e) {   }
}
async function come(id) {
  const o = owner()
  if (!o) throw new Error('ich sehe dich nicht (zu weit weg?)')
  const idealDist = 1.5 + Math.random() * 1.0
  await go(new goals.GoalNear(o.position.x, o.position.y, o.position.z, idealDist))
  await bot.lookAt(o.position.offset(0, 1.6, 0))
  if (Math.random() < 0.3 && bot.entity.onGround) {
    bot.setControlState('jump', true)
    await sleep(50 + Math.random() * 100)
    bot.setControlState('jump', false)
  }
  if (Math.random() < 0.4) {
    await sleep(200 + Math.random() * 400)
    bot.look(bot.entity.yaw, -0.3, true)
    await sleep(200)
    bot.look(bot.entity.yaw, 0.2, true)
    await sleep(200)
    bot.look(bot.entity.yaw, 0, true)
  }
  if (Math.random() < 0.2) {
    await sleep(300 + Math.random() * 500)
    bot.setControlState('back', true)
    await sleep(200 + Math.random() * 300)
    bot.setControlState('back', false)
  }
  return 'Ich bin da.'
}

async function follow() {
  const o = owner()
  if (!o) throw new Error('ich sehe dich nicht')
  followOn = true
  const idealDist = 2.5 + Math.random() * 1.5
  bot.pathfinder.setGoal(new goals.GoalFollow(o, idealDist), true)
  return 'Ich folge dir.'
}

async function attack(id, spec) {
  spec = String(spec || 'monster').toLowerCase()
  const isMonster = ['monster', 'monsters', 'mob', 'mobs', 'hostile', 'feind', 'gegner'].includes(spec)
  const match = (e) => {
    if (!e || e === bot.entity || !e.name) return false
    if (e.type === 'player') return false
    if (isMonster) return e.type === 'hostile' || HOSTILE_HINT.includes(e.name)
    return e.name.includes(spec) || (e.displayName && String(e.displayName).toLowerCase().includes(spec))
  }
  const sword = SWORDS.map((n) => bot.inventory.items().find((i) => i.name === n)).find(Boolean)
  if (sword) await bot.equip(sword, 'hand')
  const t0 = Date.now()
  let kills = 0, target = null
  let lastHit = 0, lastDodge = 0, combatBackoff = 0
  let lastTaunt = 0
  hunting = true
  try {
  while (Date.now() - t0 < 60000) {
    check(id)
    if (!target || !target.isValid) {
      if (target) kills++
      target = bot.nearestEntity((e) => match(e) && e.position.distanceTo(bot.entity.position) < 32)
      if (!target) break
      const idealDist = 2.5 + Math.random() * 1.0
      bot.pathfinder.setGoal(new goals.GoalFollow(target, idealDist), true)
    }
    const dist = target.position.distanceTo(bot.entity.position)
    const now = Date.now()

    if (dist < 4.0) {
      const lookErr = (Math.random() - 0.5) * 0.3
      await bot.lookAt(target.position.offset(0, target.height * 0.7 + lookErr, 0))

      if (now - lastDodge > 1500 + Math.random() * 2000 && Math.random() < 0.4) {
        lastDodge = now
        const strafeDir = Math.random() > 0.5 ? 1 : -1
        bot.setControlState('left', strafeDir > 0)
        bot.setControlState('right', strafeDir < 0)
        bot.setControlState('forward', true)
        setTimeout(() => {
          bot.setControlState('left', false)
          bot.setControlState('right', false)
        }, 150 + Math.random() * 200)
      }

      if (dist < 2.2) {
        if (now - combatBackoff > 800) {
          combatBackoff = now
          bot.setControlState('back', true)
          setTimeout(() => bot.setControlState('back', false), 100 + Math.random() * 150)
        }
      } else {
        bot.setControlState('back', false)
      }

      if (dist < 3.5 && now - lastDodge > 3000 && Math.random() < 0.15) {
        lastDodge = now
        const circleDir = Math.random() > 0.5 ? 1 : -1
        const targetYaw = target.position.yawTo(bot.entity.position)
        const strafeYaw = targetYaw + (circleDir * Math.PI / 2)
        bot.setControlState('left', circleDir > 0)
        bot.setControlState('right', circleDir < 0)
        bot.setControlState('forward', true)
        setTimeout(() => {
          bot.setControlState('left', false)
          bot.setControlState('right', false)
        }, 300 + Math.random() * 400)
      }

      if (dist < 3.5 && bot.entity.onGround && Math.random() < 0.08) {
        bot.setControlState('jump', true)
        setTimeout(() => bot.setControlState('jump', false), 50 + Math.random() * 100)
      }

      if (dist < 3.2 && now - lastHit > 550 + Math.random() * 200) {
        bot.attack(target);
        lastHit = now
      }
    } else {
      bot.setControlState('back', false)
    }

    await sleep(520)
  }
  } finally { hunting = false }
  bot.pathfinder.setGoal(null)
  bot.setControlState('back', false)
  bot.setControlState('left', false)
  bot.setControlState('right', false)
  return kills ? `${kills} erledigt.` : 'Nichts zum Angreifen gefunden.'
}

async function give(id, spec, count) {
  const o = owner()
  if (!o) throw new Error('ich sehe dich nicht')
  const items = findItems(spec)
  if (!items.length) throw new Error(`ich habe kein ${spec}`)
  await go(new goals.GoalNear(o.position.x, o.position.y, o.position.z, 2))
  await bot.lookAt(o.position.offset(0, 1, 0))
  let left = count || 64, given = 0
  for (const it of items) {
    if (left <= 0) break
    const n = Math.min(left, it.count)
    await bot.toss(it.type, null, n)
    left -= n; given += n
  }
  return `${given} ${spec} abgeworfen.`
}

function inventory() {
  const m = {}
  for (const i of bot.inventory.items()) m[i.name] = (m[i.name] || 0) + i.count
  const s = Object.entries(m).map(([n, c]) => `${c} ${n}`).join(', ')
  return s ? 'Inventar: ' + s : 'Mein Inventar ist leer.'
}

function status() {
  const p = bot.entity.position
  const o = owner()
  return (currentAct ? `Ich mache gerade: ${DE_ACT[currentAct]}. ` : '') + `Leben ${Math.round(bot.health)}/20, Hunger ${Math.round(bot.food)}/20, Position ${Math.round(p.x)} ${Math.round(p.y)} ${Math.round(p.z)}`
    + (o ? `, ${Math.round(o.position.distanceTo(p))} Blöcke von dir entfernt` : ', ich sehe dich nicht')
}

async function placeNear(name) {
  const it = findItems(name)[0]
  if (!it) return null
  await bot.equip(it, 'hand')
  const base = bot.entity.position.floored()
  for (const [dx, dz] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [-1, -1]]) {
    const ref = bot.blockAt(base.offset(dx, -1, dz))
    const above = bot.blockAt(base.offset(dx, 0, dz))
    if (ref && ref.boundingBox === 'block' && above && above.name === 'air') {
      try { await bot.placeBlock(ref, new Vec3(0, 1, 0)); return bot.blockAt(base.offset(dx, 0, dz)) } catch (e) {   }
    }
  }
  return null
}

async function craft(id, spec, count) {
  const item = itemByName(spec)
  if (!item) throw new Error('Gegenstand unbekannt: ' + spec)
  count = Math.max(1, count || 1)
  let table = null
  let recipes = bot.recipesFor(item.id, null, 1, null)
  if (!recipes.length) {
    const tid = mcData.blocksByName.crafting_table.id
    table = bot.findBlock({ matching: tid, maxDistance: 32 })
    if (!table && findItems('crafting_table').length) table = await placeNear('crafting_table')
    if (!table) throw new Error(`ich kann ${item.name} so nicht craften: mir fehlen Zutaten oder eine Werkbank`)
    await go(new goals.GoalNear(table.position.x, table.position.y, table.position.z, 2))
    recipes = bot.recipesFor(item.id, null, 1, table)
  }
  if (!recipes.length) throw new Error(`mir fehlen Zutaten für ${item.name} (nur direkte Rezepte, ggf. erst Zwischenprodukte craften)`)
  const times = Math.ceil(count / (recipes[0].result.count || 1))
  await bot.craft(recipes[0], times, table)
  return `${item.name} gecraftet.`
}

const DE_TOOL = { wooden_pickaxe: 'Holzspitzhacke', stone_pickaxe: 'Steinspitzhacke', iron_pickaxe: 'Eisenspitzhacke',
  diamond_pickaxe: 'Diamantspitzhacke', netherite_pickaxe: 'Netherit-Spitzhacke' }
const TIERS = ['wooden', 'leather', 'golden', 'stone', 'chainmail', 'iron', 'diamond', 'netherite']
const rank = (i) => TIERS.findIndex((t) => i.name.startsWith(t))
function bestOf(rx) {
  const l = bot.inventory.items().filter((i) => rx.test(i.name))
  l.sort((a, b) => rank(b) - rank(a))
  return l[0]
}
function missingTool(block) {
  const need = block && block.harvestTools && Object.keys(block.harvestTools).length > 0
  if (!need || bot.inventory.items().some((i) => block.canHarvest(i.type))) return null
  const names = Object.keys(block.harvestTools).map((id) => mcData.items[id] && mcData.items[id].name).filter(Boolean)
  const order = ['wooden_pickaxe', 'stone_pickaxe', 'iron_pickaxe', 'diamond_pickaxe', 'netherite_pickaxe']
  return order.find((n) => names.includes(n)) || names[0] || 'pickaxe'
}
function equipWeapon() {
  const w = bestOf(/_sword$/) || bestOf(/_axe$/)
  if (w && !(bot.heldItem && bot.heldItem.name === w.name)) bot.equip(w, 'hand').catch(() => {})
  return !!w
}
async function equipArmor() {
  for (const [suf, slot] of [['helmet', 'head'], ['chestplate', 'torso'], ['leggings', 'legs'], ['boots', 'feet']]) {
    const items = bot.inventory.items().filter((i) => i.name.endsWith('_' + suf))
    if (!items.length) continue
    items.sort((a, b) => rank(b) - rank(a))
    const cur = bot.inventory.slots[bot.getEquipmentDestSlot(slot)]
    if (cur && rank(cur) >= rank(items[0])) continue
    try { await bot.equip(items[0], slot) } catch (e) {   }
  }
}
async function eatNow() {
  if (eating) return
  const food = bot.inventory.items().find((i) => mcData.foodsByName && mcData.foodsByName[i.name])
  if (!food) return
  eating = true
  try {
    await bot.equip(food, 'hand')
    await bot.look(bot.entity.yaw, -0.2, true)
    await sleep(300 + Math.random() * 500)
    await bot.consume()
    if (Math.random() < 0.3) {
      await sleep(200 + Math.random() * 400)
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
      bot.look(yaw, (Math.random() - 0.5) * 0.5, true)
    }
  } catch (e) {   } finally { eating = false }
}
const hostiles = (r) => Object.values(bot.entities).filter((e) => e && e.position && e.name !== 'enderman' &&
  (e.type === 'hostile' || HOSTILE_HINT.includes(e.name)) && e.name !== 'piglin' && e.position.distanceTo(bot.entity.position) < r)

let lastHit = 0, lastDodge = 0, combatBackoff = 0
function defenseTick() {
  if (!bot.entity || hunting || !mcData) return
  const foe = hostiles(guardOn ? 12 : 6).sort((a, b) =>
    a.position.distanceTo(bot.entity.position) - b.position.distanceTo(bot.entity.position))[0]
  if (foe) {
    fighting = true; lastFight = Date.now()
    if (!equipWeapon() && Date.now() - warnedGear > 120000) {
      warnedGear = Date.now(); out({ type: 'event', msg: 'Ich habe keine Waffe! Gib mir bitte ein Schwert oder eine Axt.' })
    }
    const dist = foe.position.distanceTo(bot.entity.position)
    const idealDist = 2.8 + Math.random() * 0.8

    if (guardTarget !== foe.id) {
      guardTarget = foe.id;
      bot.pathfinder.setGoal(new goals.GoalFollow(foe, idealDist), true)
    }

    const now = Date.now()
    if (dist < 3.6) {
      const lookErr = (Math.random() - 0.5) * 0.3
      bot.lookAt(foe.position.offset(0, foe.height * 0.7 + lookErr, 0))

      if (now - lastDodge > 1500 + Math.random() * 2000 && Math.random() < 0.4) {
        lastDodge = now
        const strafeYaw = bot.entity.yaw + (Math.random() > 0.5 ? Math.PI / 2 : -Math.PI / 2)
        bot.setControlState('left', Math.random() > 0.5)
        bot.setControlState('right', Math.random() < 0.5)
        bot.setControlState('forward', true)
        setTimeout(() => {
          bot.setControlState('left', false)
          bot.setControlState('right', false)
        }, 150 + Math.random() * 200)
      }

      if (dist < 3.5 && now - lastDodge > 3000 && Math.random() < 0.1) {
        lastDodge = now
        const circleDir = Math.random() > 0.5 ? 1 : -1
        const targetYaw = foe.position.yawTo(bot.entity.position)
        bot.setControlState('left', circleDir > 0)
        bot.setControlState('right', circleDir < 0)
        bot.setControlState('forward', true)
        setTimeout(() => {
          bot.setControlState('left', false)
          bot.setControlState('right', false)
        }, 300 + Math.random() * 400)
      }

      if (dist < 3.5 && bot.entity.onGround && Math.random() < 0.05) {
        bot.setControlState('jump', true)
        setTimeout(() => bot.setControlState('jump', false), 50 + Math.random() * 100)
      }

      if (dist < 2.2) {
        if (now - combatBackoff > 800) {
          combatBackoff = now
          bot.setControlState('back', true)
          setTimeout(() => bot.setControlState('back', false), 100 + Math.random() * 150)
        }
      } else {
        bot.setControlState('back', false)
      }

      if (dist < 3.2 && now - lastHit > 550 + Math.random() * 200) {
        bot.attack(foe);
        lastHit = now
      }
    } else {
      bot.setControlState('back', false)
    }
  } else if (fighting) {
    fighting = false; guardTarget = null
    bot.setControlState('back', false)
    try { bot.pathfinder.setGoal(null) } catch (e) {   }
    if (followOn || guardOn) { const o = owner(); if (o) bot.pathfinder.setGoal(new goals.GoalFollow(o, 3), true) }
  } else if (guardOn) {
    const o = owner()
    if (o && guardTarget !== 'owner') { guardTarget = 'owner'; bot.pathfinder.setGoal(new goals.GoalFollow(o, 3), true) }
  }
}
setInterval(() => { try { defenseTick() } catch (e) {   } }, 250)

async function guardMe() {
  guardOn = true
  equipArmor(); const hasW = equipWeapon()
  const o = owner()
  if (o) { guardTarget = 'owner'; bot.pathfinder.setGoal(new goals.GoalFollow(o, 3), true) }
  return hasW ? 'Ich beschütze dich.' : 'Ich beschütze dich, habe aber keine Waffe. Gib mir bitte ein Schwert oder eine Axt.'
}
async function gearCheck() {
  await equipArmor(); equipWeapon()
  const miss = []
  if (!bestOf(/_sword$/) && !bestOf(/_axe$/)) miss.push('eine Waffe')
  if (!bestOf(/_pickaxe$/)) miss.push('eine Spitzhacke')
  if (![5, 6, 7, 8].some((n) => bot.inventory.slots[n]) && !bot.inventory.items().some((i) => /_(helmet|chestplate|leggings|boots)$/.test(i.name))) miss.push('Rüstung')
  if (!bot.inventory.items().some((i) => mcData.foodsByName && mcData.foodsByName[i.name])) miss.push('Essen')
  return miss.length ? 'Mir fehlt: ' + miss.join(', ') + '. Gib mir das bitte.' : 'Ich bin gut ausgerüstet.'
}
const GEAR = [[/schwert|sword/, /_sword$/], [/axt|axe/, /_axe$/], [/spitzhacke|pickaxe|hacke/, /_pickaxe$/],
  [/schaufel|shovel/, /_shovel$/], [/schild|shield/, /^shield$/]]
async function equipByWord(w) {
  w = String(w || '').toLowerCase()
  const g = GEAR.find((x) => x[0].test(w))
  const it = g ? bestOf(g[1]) : bot.inventory.items().find((i) => i.name.includes(w.replace(/\s+/g, '_')))
  if (!it) throw new Error('ich habe kein ' + w)
  await bot.equip(it, it.name === 'shield' ? 'off-hand' : 'hand')
  return w + ' ist in der Hand.'
}

function blueprint(shape, size, dir, base) {
  const cells = []
  const [dx, dz] = dir
  const px = -dz, pz = dx
  const c = base.offset(dx * (3 + Math.ceil(size / 2)), 0, dz * (3 + Math.ceil(size / 2)))
  const at = (a, b, y) => c.offset(px * a + dx * b, y, pz * a + dz * b)
  const h = Math.floor(size / 2)
  if (shape === 'hut') {
    for (let y = 0; y < 3; y++) {
      for (let a = -h; a <= h; a++) {
        for (let b = -h; b <= h; b++) {
          const wall = Math.abs(a) === h || Math.abs(b) === h
          if (!wall) continue
          if (b === -h && a === 0 && y < 2) continue
          cells.push(at(a, b, y))
        }
      }
    }
    for (let a = -h; a <= h; a++) for (let b = -h; b <= h; b++) cells.push(at(a, b, 3))
  } else if (shape === 'tower') {
    for (let y = 0; y < size; y++) {
      for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) {
        if (Math.abs(a) === 1 || Math.abs(b) === 1) { if (!(y < 2 && b === -1 && a === 0)) cells.push(at(a, b, y)) }
      }
    }
  } else if (shape === 'wall') {
    for (let y = 0; y < 3; y++) for (let a = -Math.floor(size / 2); a <= Math.floor(size / 2); a++) cells.push(at(a, 0, y))
  }
  return cells
}

async function build(id, shape, size, material) {
  shape = ['hut', 'tower', 'wall'].includes(shape) ? shape : 'hut'
  size = Math.max(3, Math.min(size || (shape === 'tower' ? 6 : 5), 9))
  if (shape === 'hut' && size % 2 === 0) size++
  const base = bot.entity.position.floored()
  const yaw = bot.entity.yaw
  const dir = Math.abs(Math.sin(yaw)) > Math.abs(Math.cos(yaw)) ? [-Math.sign(Math.sin(yaw)), 0] : [0, -Math.sign(Math.cos(yaw))]
  const cells = blueprint(shape, size, dir, base)
  let stacks = material ? findItems(material) : bot.inventory.items().filter((i) => BUILD_OK.test(i.name))
  const total = stacks.reduce((s, i) => s + i.count, 0)
  if (!material) {
    const byName = {}
    for (const i of stacks) byName[i.name] = (byName[i.name] || 0) + i.count
    const best = Object.entries(byName).sort((a, b) => b[1] - a[1])[0]
    if (best) stacks = stacks.filter((i) => i.name === best[0])
  }
  const have = stacks.reduce((s, i) => s + i.count, 0)
  if (!stacks.length) throw new Error('ich habe kein Baumaterial (z.B. erst Bruchstein oder Holzbretter sammeln)')
  if (have < cells.length) throw new Error(`ich brauche ${cells.length} Blöcke, habe aber nur ${have} ${stacks[0].name}`)
  log(`Baue ${shape} mit ${cells.length} Blöcken aus ${stacks[0].name} ...`)
  const dirs = [new Vec3(0, -1, 0), new Vec3(1, 0, 0), new Vec3(-1, 0, 0), new Vec3(0, 0, 1), new Vec3(0, 0, -1), new Vec3(0, 1, 0)]
  cells.sort((p, q) => p.y - q.y)
  let todo = cells, placed = 0
  for (let pass = 0; pass < 2 && todo.length; pass++) {
    const failed = []
    for (const cell of todo) {
      check(id)
      const cur = bot.blockAt(cell)
      if (!cur || cur.name !== 'air') { if (cur && cur.name !== 'air') placed++; continue }
      let ref = null, face = null
      for (const d of dirs) {
        const nb = bot.blockAt(cell.plus(d))
        if (nb && nb.boundingBox === 'block') { ref = nb; face = d.scaled(-1); break }
      }
      if (!ref) { failed.push(cell); continue }
      try {
        if (bot.entity.position.distanceTo(cell) > 4) await go(new goals.GoalNear(cell.x, cell.y, cell.z, 3))
        const it = bot.inventory.items().find((i) => i.name === stacks[0].name)
        if (!it) throw new Error('Material alle')
        await bot.equip(it, 'hand')

        await bot.lookAt(cell.offset(0.5, 0.5, 0.5))
        await sleep(100 + Math.random() * 200)

        await bot.placeBlock(ref, face)
        placed++

        if (Math.random() < 0.15) {
          await sleep(300 + Math.random() * 800)
          const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
          const lookPitch = (Math.random() - 0.5) * 0.8
          bot.look(lookYaw, lookPitch, true)
        }
      } catch (e) {
        if (e.message === 'abgebrochen' || e.message === 'Material alle') throw e
        failed.push(cell)
      }
    }
    todo = failed
    if (todo.length) { try { await go(new goals.GoalNear(base.x, base.y, base.z, 1)) } catch (e) {   } }
  }
  if (todo.length === 0 && placed > 0) {
    await sleep(500 + Math.random() * 500)
    for (let i = 0; i < 2; i++) {
      const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 2.5
      bot.look(lookYaw, (Math.random() - 0.5) * 0.5, true)
      await sleep(800 + Math.random() * 800)
    }
  }
  return todo.length ? `${shape} gebaut, aber ${todo.length} Blöcke konnte ich nicht setzen (Gelände?).` : `${shape} ist fertig (${placed} Blöcke).`
}

const LIQ = /^(lava|water|flowing_lava|flowing_water|bubble_column)$/
const NATURAL = /^(stone|deepslate|dirt|grass_block|coarse_dirt|podzol|rooted_dirt|gravel|sand|red_sand|sandstone|andesite|diorite|granite|tuff|calcite|clay|moss_block|dripstone_block|basalt|blackstone|netherrack|snow|snow_block|short_grass|tall_grass|fern|.*_ore)$/
const FACES6 = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]
const ORE_Y = { coal: 45, iron: 16, copper: 40, gold: -16, redstone: -58, lapis: 0, diamond: -58, emerald: 100 }
const nameAt = (p) => { const b = bot.blockAt(p); return b ? b.name : 'unknown' }
const isAir = (n) => n === 'air' || n === 'cave_air' || n === 'void_air'
const solidAt = (p) => { const b = bot.blockAt(p); return !!b && b.boundingBox === 'block' }
function liquidNear(p, r = 1) {
  for (let x = -r; x <= r; x++) for (let y = -r; y <= r; y++) for (let z = -r; z <= r; z++) if (LIQ.test(nameAt(p.offset(x, y, z)))) return true
  return false
}
const exposed = (p) => FACES6.some((f) => isAir(nameAt(p.offset(f[0], f[1], f[2]))))
const standable = (p) => isAir(nameAt(p)) && isAir(nameAt(p.offset(0, 1, 0))) && solidAt(p.offset(0, -1, 0)) && !LIQ.test(nameAt(p.offset(0, -1, 0)))
const eye = () => bot.entity.position.offset(0, 1.62, 0)

async function reachSpot(id, block) {
  const bp = block.position
  const me = bot.entity.position
  if (eye().distanceTo(bp.offset(0.5, 0.5, 0.5)) <= 4.4 && !(Math.floor(me.x) === bp.x && Math.floor(me.z) === bp.z && bp.y < Math.floor(me.y))) return true
  const spots = []
  for (let x = -3; x <= 3; x++) for (let z = -3; z <= 3; z++) for (let y = -5; y <= 1; y++) {
    if (x === 0 && z === 0) continue
    const c = bp.offset(x, y, z)
    if (!standable(c)) continue
    if (c.offset(0.5, 1.62, 0.5).distanceTo(bp.offset(0.5, 0.5, 0.5)) > 4.4) continue
    spots.push(c)
  }
  spots.sort((a, b) => a.distanceTo(me) - b.distanceTo(me))
  moves.canDig = false
  for (const c of spots.slice(0, 4)) {
    check(id)
    try { await go(new goals.GoalBlock(c.x, c.y, c.z)); return true } catch (e) { if (e.message === 'abgebrochen') throw e }
  }
  return false
}

async function digStep(id, sx, sz, down) {
  const me = bot.entity.position.floored()
  const A = me.offset(sx, 1, sz), B = me.offset(sx, 0, sz), C = me.offset(sx, -1, sz)
  const cells = down ? [A, B, C] : [A, B]
  const feet = down ? C : B
  for (const c of cells.concat([feet.offset(0, -1, 0), A.offset(0, 1, 0), feet.offset(sx, 0, sz), feet.offset(sx, 1, sz)])) {
    if (LIQ.test(nameAt(c))) return 'liquid'
  }
  for (const c of cells) {
    check(id)
    const b = bot.blockAt(c)
    if (!b) return 'blocked'
    if (isAir(b.name)) continue
    if (!NATURAL.test(b.name)) return 'blocked'
    await equipBest(b)

    await bot.lookAt(c.offset(0.5, 0.5, 0.5))
    await sleep(100 + Math.random() * 200)

    try {
      await bot.dig(b)

      if (Math.random() < 0.15) {
        await sleep(200 + Math.random() * 500)
        const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
        const lookPitch = (Math.random() - 0.5) * 0.8
        bot.look(lookYaw, lookPitch, true)
      }
    } catch (e) { return 'blocked' }
  }
  const floor = bot.blockAt(feet.offset(0, -1, 0))
  if (!floor || LIQ.test(floor.name)) return 'liquid'
  if (floor.boundingBox !== 'block') return 'drop'
  moves.canDig = false
  await go(new goals.GoalBlock(feet.x, feet.y, feet.z))
  return 'ok'
}

async function tunnelTo(id, bp) {
  for (let i = 0; i < 90; i++) {
    check(id)
    const b = bot.blockAt(bp)
    if (!b || isAir(b.name)) return 'mined'
    const me = bot.entity.position.floored()
    const dx = bp.x - me.x, dz = bp.z - me.z, dy = bp.y - me.y
    if (dx === 0 && dz === 0) {
      if (dy > 0 && dy <= 2) {
        await equipBest(b)
        await bot.lookAt(bp.offset(0.5, 0.5, 0.5))
        await sleep(100 + Math.random() * 200)
        await bot.dig(b)
        await sleep(300 + Math.random() * 200)
        return 'mined'
      }
      return false
    }
    if (dy > 2) return false
    let sx = 0, sz = 0
    if (Math.abs(dx) >= Math.abs(dz)) sx = Math.sign(dx); else sz = Math.sign(dz)
    const r = await digStep(id, sx, sz, dy < 0 ? 1 : 0)
    if (r !== 'ok') return false

    if (Math.random() < 0.08) {
      await sleep(300 + Math.random() * 800)
      const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
      const lookPitch = (Math.random() - 0.5) * 0.8
      bot.look(lookYaw, lookPitch, true)
    }
  }
  return false
}

async function findCave(id) {
  const cid = mcData.blocksByName.cave_air && mcData.blocksByName.cave_air.id
  if (!cid) return null
  const me = bot.entity.position
  const cand = bot.findBlocks({ matching: cid, maxDistance: 96, count: 80 })
    .filter((p) => standable(p) && !liquidNear(p, 1))
    .sort((a, b) => a.distanceTo(me) - b.distanceTo(me))
  moves.canDig = false
  for (const p of cand.slice(0, 5)) {
    check(id)
    try { await go(new goals.GoalBlock(p.x, p.y, p.z)); return p } catch (e) { if (e.message === 'abgebrochen') throw e }
  }
  return null
}

async function exploreCave(id, ids) {
  const cid = mcData.blocksByName.cave_air && mcData.blocksByName.cave_air.id
  for (let hop = 0; hop < 14; hop++) {
    check(id)
    if (bot.findBlocks({ matching: ids, maxDistance: 32, count: 1 }).length) return true
    if (!cid) return false
    const me = bot.entity.position
    const cand = bot.findBlocks({ matching: cid, maxDistance: 40, count: 120 })
      .filter((p) => p.distanceTo(me) > 8 && standable(p) && !liquidNear(p, 1))
    if (!cand.length) return false
    const p = cand[Math.floor(Math.random() * cand.length)]
    try {
      await go(new goals.GoalBlock(p.x, p.y, p.z))

      if (Math.random() < 0.4) {
        await sleep(300 + Math.random() * 700)
        const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 2
        const lookPitch = (Math.random() - 0.5) * 1
        bot.look(lookYaw, lookPitch, true)
      }
    } catch (e) { if (e.message === 'abgebrochen') throw e }
  }
  return false
}

async function deepSearch(id, spec, ids) {
  const key = Object.keys(ORE_Y).find((k) => String(spec).toLowerCase().includes(k))
  if (!key) return false
  say('Hier sehe ich kein ' + spec + '. Ich suche eine Höhle.')
  const cave = await findCave(id)
  if (cave) {
    remember('cave', cave)
    if (await exploreCave(id, ids)) return true
  }
  if (autoRun) return false
  const ty = ORE_Y[key] + 2
  const me0 = bot.entity.position
  const yaw = bot.entity.yaw
  const dirs = [[-Math.sign(Math.sin(yaw)) || 0, 0], [0, -Math.sign(Math.cos(yaw)) || 0]]
  let [sx, sz] = Math.abs(Math.sin(yaw)) > Math.abs(Math.cos(yaw)) ? dirs[0] : dirs[1]
  if (!sx && !sz) sx = 1
  say('Keine Höhle in der Nähe. Ich grabe eine Treppe nach unten.')
  let steps = 0, lastCheck = 0
  while (steps < 140) {
    check(id)
    const me = bot.entity.position.floored()
    const down = me.y > ty ? 1 : 0
    if (!down && steps > 100) return false
    const r = await digStep(id, sx, sz, down)
    steps++
    if (r === 'drop') { remember('cave', bot.entity.position.floored()); return await exploreCave(id, ids) }
    if (r === 'liquid') { say('Vorsicht, Lava oder Wasser voraus. Ich höre hier auf.'); return false }
    if (r === 'blocked') {
      const [ox, oz] = [sx, sz]; sx = oz; sz = ox
      if (steps > 3 && Math.random() < 0.3) { sx = -sx; sz = -sz }
      continue
    }
    if (steps - lastCheck >= 4) {
      lastCheck = steps
      if (bot.findBlocks({ matching: ids, maxDistance: 20, count: 1 }).length) return true
    }
    if (!down && steps % 10 === 0 && bot.entity.position.distanceTo(me0) > 150) return false
  }
  return false
}

function ranked(ids, dist, bad) {
  const me = bot.entity.position
  return bot.findBlocks({ matching: ids, maxDistance: dist, count: 64 })
    .filter((p) => !bad.has(p.toString()) && !liquidNear(p, 1))
    .map((p) => ({ p, s: p.distanceTo(me) + (exposed(p) ? 0 : 14) + Math.max(0, Math.abs(p.y - me.y) - 2) * 1.2 + (p.y > me.y + 3 ? 25 : 0) }))
    .sort((a, b) => a.s - b.s).map((x) => x.p)
}

async function pickup(id, around) {
  await sleep(700)
  moves.canDig = false
  for (let k = 0; k < 5; k++) {
    check(id)
    const ref = around || bot.entity.position
    const items = Object.values(bot.entities).filter((e) => e.name === 'item' && e.position.distanceTo(ref) < 7 &&
      e.position.distanceTo(bot.entity.position) < 12)
      .sort((a, b) => a.position.distanceTo(bot.entity.position) - b.position.distanceTo(bot.entity.position))
    if (!items.length) return true
    const it = items[0]
    if (it.position.distanceTo(bot.entity.position) < 1.2) { await sleep(250); continue }
    const before = bot.entity.position.clone()
    let reached = true
    try { await go(new goals.GoalNear(it.position.x, it.position.y, it.position.z, 0.7)) } catch (e) {
      if (e.message === 'abgebrochen') throw e
      reached = false
    }
    if (!reached || (bot.entity.position.distanceTo(before) < 0.3 && it.position.distanceTo(bot.entity.position) > 1.6)) {
      const me = bot.entity.position.floored()
      const dx = Math.floor(it.position.x) - me.x, dz = Math.floor(it.position.z) - me.z, dy = Math.floor(it.position.y) - me.y
      if (dx === 0 && dz === 0) return false
      let sx = 0, sz = 0
      if (Math.abs(dx) >= Math.abs(dz)) sx = Math.sign(dx); else sz = Math.sign(dz)
      if (await digStep(id, sx, sz, dy < 0 ? 1 : 0) !== 'ok') return false
    }
  }
  return true
}

async function collect(id, spec, count) {
  const ids = blockIds(spec)
  if (!ids.length) throw new Error('Block unbekannt: ' + spec)
  count = Math.max(1, Math.min(count || 5, 128))
  moves.canDig = false
  const bad = new Set()
  let got = 0, fails = 0, searches = 0
  while (got < count) {
    check(id)
    let cand = ranked(ids, 64, bad)
    if (!cand.length) cand = ranked(ids, 128, bad).filter((p) => p.distanceTo(bot.entity.position) < 128)
    if (!cand.length) {
      if (searches++ < 3 && await deepSearch(id, spec, ids)) continue
      throw new Error(`keine weiteren ${spec} gefunden (gesammelt: ${got})`)
    }
    const block = bot.blockAt(cand[0])
    const miss = missingTool(block)
    if (miss) throw new Error(`für ${spec} brauche ich eine ${DE_TOOL[miss] || miss}. Wirf sie mir bitte vor die Füße und sag es nochmal.`)
    try {
      let how = false
      if (exposed(block.position) && await reachSpot(id, block)) how = 'spot'
      if (!how) how = await tunnelTo(id, block.position)
      if (!how) throw new Error('nicht erreichbar')
      check(id)
      if (how === 'spot') {
        const b2 = bot.blockAt(block.position)
        if (!b2 || b2.name !== block.name) continue
        const me = bot.entity.position.floored()
        if (b2.position.x === me.x && b2.position.z === me.z && b2.position.y < me.y) throw new Error('liegt unter mir')
        await equipBest(b2)

        await bot.lookAt(b2.position.offset(0.5, 0.5, 0.5))
        await sleep(100 + Math.random() * 200)

        await bot.dig(b2)

        if (Math.random() < 0.2) {
          await sleep(200 + Math.random() * 600)
          const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
          const lookPitch = (Math.random() - 0.5) * 0.8
          bot.look(lookYaw, lookPitch, true)
        }
      }
      got++

      if (got < count && Math.random() < 0.25) {
        await sleep(300 + Math.random() * 700)
      }

      await pickup(id, block.position)
    } catch (e) {
      if (e.message === 'abgebrochen') throw e
      bad.add(cand[0].toString())
      if (++fails > 12) throw new Error(`komme nicht an die ${spec} heran (gesammelt: ${got})`)
    }
  }
  return `${got} ${spec} gesammelt.`
}

async function caveAction(id) {
  say('Ich suche eine Höhle.')
  let p = await findCave(id)
  if (p) { remember('cave', p); return `Ich bin in einer Höhle bei ${p.x} ${p.y} ${p.z}.` }
  const r = await deepSearch(id, 'iron', blockIds('iron_ore'))
  return r ? 'Ich habe einen Weg nach unten gegraben und Erz gefunden.' : 'Ich habe keine Höhle gefunden.'
}

const fs = require('fs')
const PERS_FILE = process.env.JARVIS_PERS || ''
const IDLE_MS = (parseFloat(process.env.JARVIS_IDLE) || 60) * 1000
const ACTS = ['mining', 'woodcutting', 'hunting', 'exploring', 'building', 'flowers', 'social']
const BASE = { mining: 0.55, woodcutting: 0.5, hunting: 0.4, exploring: 0.5, building: 0.3, flowers: 0.3, social: 0.6 }
const DE_ACT = { mining: 'Bergbau', woodcutting: 'Holzfällen', hunting: 'Jagen', exploring: 'Erkunden', building: 'Bauen',
  flowers: 'Blumen sammeln', social: 'bei dir sein' }
const DE_ING = { mining: 'Ich gehe Erz abbauen.', woodcutting: 'Ich hacke ein bisschen Holz.', hunting: 'Ich gehe jagen.',
  exploring: 'Ich schaue mir die Gegend an.', building: 'Ich baue mir was.', flowers: 'Ich pflücke Blumen.', social: 'Ich bleibe bei dir.' }
const REMARKS = {
  mining: ['Ich hab Lust auf Erz.', 'Ich schau mal, ob ich was Glänzendes finde.', 'Zeit für den Bergbau!'],
  woodcutting: ['Ich geh mal Holz hacken.', 'Holz kann man immer brauchen.', 'Ich fälle ein paar Bäume.'],
  hunting: ['Ich hab Hunger auf was Gebratenes. Ich geh jagen.', 'Ich jage mal ein bisschen.', 'Mal sehen, was da draußen so rumläuft.'],
  exploring: ['Ich schau mich mal um.', 'Ich will sehen, was hinter dem Hügel ist.', 'Ich erkunde ein bisschen.'],
  building: ['Ich baue mir eine kleine Hütte.', 'Ich hab Lust zu bauen.'],
  flowers: ['Ich such mir ein paar schöne Blumen.', 'Blumen sind schön, ich sammle welche.'],
  social: ['Ich bleibe lieber bei dir.', 'Was machen wir als Nächstes?', 'Hier ist es gemütlich.'],
}
const FLOWERS = ['poppy', 'dandelion', 'cornflower', 'azure_bluet', 'oxeye_daisy', 'allium', 'blue_orchid', 'red_tulip', 'pink_tulip']
const FLOWER_DE = { poppy: 'Mohnblumen', dandelion: 'Löwenzahn', cornflower: 'Kornblumen', azure_bluet: 'Porzellansternchen',
  oxeye_daisy: 'Margeriten', allium: 'Zierlauch', blue_orchid: 'blaue Orchideen', red_tulip: 'rote Tulpen', pink_tulip: 'rosa Tulpen' }
const ORE_DE = { iron: 'Eisen', coal: 'Kohle', copper: 'Kupfer' }
const clamp = (v) => Math.max(0.05, Math.min(1, v))
const rint = (n) => Math.floor(Math.random() * n)
const pickOne = (a) => a[rint(a.length)]

function loadPers() {
  try { const d = JSON.parse(fs.readFileSync(PERS_FILE, 'utf8')); if (d && d.likes) return d } catch (e) {   }
  const likes = {}
  for (const a of ACTS) likes[a] = clamp(BASE[a] + (Math.random() - 0.5) * 0.5)
  return { born: Date.now(), likes, initial: Object.assign({}, likes), favFlower: pickOne(FLOWERS), favOre: pickOne(['iron', 'coal', 'copper']),
    places: {}, history: [], autonomy: true, done: 0 }
}
let pers = loadPers()
function savePers() { try { if (PERS_FILE) fs.writeFileSync(PERS_FILE, JSON.stringify(pers, null, 1)) } catch (e) {   } }
savePers()

function remember(name, p) { pers.places[name] = [Math.round(p.x), Math.round(p.y), Math.round(p.z)]; savePers() }
function say(m) { out({ type: 'log', msg: m }); try { bot.chat(m) } catch (e) {   } }

let autoRun = false, userTasks = 0, lastActivity = Date.now(), autoBusy = false, currentAct = '', healthMin = 20, lastRemark = 0
bot.on('health', () => { if (bot.health < healthMin) healthMin = bot.health })

function adjust(act, d, why) {
  if (!act || pers.likes[act] === undefined) return
  const before = pers.likes[act]
  pers.likes[act] = clamp(before + d)
  savePers()
  log(`Vorliebe ${DE_ACT[act]}: ${before.toFixed(2)} -> ${pers.likes[act].toFixed(2)} (${why})`)
}

function blockCount() {
  return bot.inventory.items().filter((i) => BUILD_OK.test(i.name)).reduce((s, i) => s + i.count, 0)
}

function chooseActivity() {
  const recent = pers.history.slice(-3).map((h) => h.act)
  const o = owner()
  const dOwner = o ? o.position.distanceTo(bot.entity.position) : null
  let best = null, bs = -1
  for (const a of ACTS) {
    let s = pers.likes[a] * (0.7 + Math.random() * 0.6)
    if (recent[recent.length - 1] === a) s *= 0.35
    else if (recent.includes(a)) s *= 0.7
    if (a === 'hunting' && bot.food <= 12) s *= 2.5
    if (a === 'mining' && !bestOf(/_pickaxe$/)) s *= 0.05
    if (a === 'building' && blockCount() < 31) s *= 0
    if (a === 'social') { if (dOwner === null) s *= 0.2; else if (dOwner > 30) s *= 2.5 }
    if (bot.health < 8 && a !== 'social') s *= 0.3
    if (dOwner !== null && dOwner > 90 && a !== 'social') s *= 0.2
    if (s > bs) { bs = s; best = a }
  }
  const d = pickOne(ACTS)
  pers.likes[d] = clamp(pers.likes[d] + (Math.random() - 0.5) * 0.04)
  return best
}

const ACT = {
  async woodcutting(id) {
    const count = 4 + rint(5)
    let res = await collect(id, 'log', count)
    if (Math.random() < 0.4) {
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 2
      bot.look(yaw, (Math.random() - 0.5) * 0.5, true)
      await sleep(500 + Math.random() * 1000)
    }
    if (Math.random() < 0.3) {
      const me = bot.entity.position
      const logs = bot.findBlocks({ matching: blockIds('log'), maxDistance: 20, count: 5 })
        .filter(p => p.distanceTo(me) > 4)
      if (logs.length) {
        try {
          await go(new goals.GoalNear(logs[0].x, logs[0].y, logs[0].z, 2))
          if (Math.random() < 0.4) {
            await sleep(200 + Math.random() * 500)
            const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 2
            bot.look(lookYaw, (Math.random() - 0.5) * 0.5, true)
          }
          await sleep(300 + Math.random() * 500)
        } catch (e) {   }
      }
    }
    return res
  },
  async mining(id) {
    const ore = Math.random() < 0.6 ? pers.favOre : pickOne(['coal', 'iron', 'copper'])
    const count = 3 + rint(4)
    let res = await collect(id, ore + '_ore', count)
    if (Math.random() < 0.5) {
      await sleep(300 + Math.random() * 800)
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
      bot.look(yaw, (Math.random() - 0.5) * 0.5, true)
    }
    if (Math.random() < 0.2) {
      await sleep(500 + Math.random() * 1000)
      bot.look(bot.entity.yaw, 0.8, true)
      await sleep(300 + Math.random() * 500)
      bot.look(bot.entity.yaw, 0, true)
    }
    if (Math.random() < 0.15) {
      await sleep(1000 + Math.random() * 2000)
      bot.look(bot.entity.yaw + (Math.random() - 0.5) * 1.0, -0.3, true)
      await sleep(800 + Math.random() * 1200)
      bot.look(bot.entity.yaw, 0, true)
    }
    return res
  },
  async hunting(id) { return attack(id, pickOne(['cow', 'pig', 'sheep', 'chicken'])) },
  async flowers(id) {
    const count = 3 + rint(3)
    let res = await collect(id, pers.favFlower, count)
    if (Math.random() < 0.6) {
      await sleep(200 + Math.random() * 600)
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 2
      bot.look(yaw, (Math.random() - 0.5) * 0.5, true)
    }
    return res
  },
  async building(id) {
    const shapes = ['hut', 'tower', 'wall']
    const shape = pickOne(shapes)
    const size = shape === 'tower' ? (4 + rint(3)) : (4 + rint(3))
    if (blockCount() < 30 && Math.random() < 0.4) {
      const need = shape === 'wall' ? 20 : 30
      say(`Ich brauch noch ${shape === 'wall' ? 'Stein' : 'Blöcke'} fürs Bauen.`)
      await collect(id, 'cobblestone', need)
    }
    if (Math.random() < 0.5) {
      await sleep(500 + Math.random() * 1000)
      const lookYaw = bot.entity.yaw + (Math.random() - 0.5) * 2
      bot.look(lookYaw, (Math.random() - 0.5) * 0.5, true)
    }
    const result = await build(id, shape, size, null)
    if (Math.random() < 0.4) {
      await sleep(500 + Math.random() * 1000)
      for (let i = 0; i < 2; i++) {
        const angle = Math.random() * Math.PI * 2
        const me = bot.entity.position
        const tx = Math.round(me.x + Math.cos(angle) * 3)
        const tz = Math.round(me.z + Math.sin(angle) * 3)
        try {
          await go(new goals.GoalNearXZ(tx, tz, 1))
          await sleep(300 + Math.random() * 500)
          bot.look(bot.entity.yaw + (Math.random() - 0.5) * 1.5, (Math.random() - 0.5) * 0.5, true)
          await sleep(500 + Math.random() * 800)
        } catch (e) {   }
      }
    }
    return result
  },
  async exploring(id) {
    const me = bot.entity.position
    const a = Math.random() * Math.PI * 2, r = 20 + rint(25)
    const tx = Math.round(me.x + Math.cos(a) * r), tz = Math.round(me.z + Math.sin(a) * r)
    await go(new goals.GoalNearXZ(tx, tz, 3))
    for (let i = 0; i < 3; i++) {
      if (Math.random() < 0.7) {
        await sleep(1000 + Math.random() * 2000)
        const yaw = bot.entity.yaw + (Math.random() - 0.5) * 3
        const pitch = (Math.random() - 0.5) * 1
        bot.look(yaw, pitch, true)
      }
    }
    return 'ok'
  },
  async social(id) {
    const o = owner()
    if (!o) throw new Error('keine Spieler in Sicht')
    const dist = 1.5 + Math.random() * 1.0
    await go(new goals.GoalNear(o.position.x, o.position.y, o.position.z, dist))
    check(id)
    await bot.lookAt(o.position.offset(0, 1.6, 0))
    const actions = ['jump', 'nod', 'look_around', 'circle', 'gift']
    const action = pickOne(actions)
    if (action === 'jump') {
      for (let i = 0; i < 2; i++) {
        bot.setControlState('jump', true)
        await sleep(250)
        bot.setControlState('jump', false)
        await sleep(350)
      }
    } else if (action === 'nod') {
      for (let i = 0; i < 2; i++) {
        bot.look(bot.entity.yaw, -0.3, true)
        await sleep(200)
        bot.look(bot.entity.yaw, 0.2, true)
        await sleep(200)
      }
      bot.look(bot.entity.yaw, 0, true)
    } else if (action === 'circle') {
      for (let i = 0; i < 2; i++) {
        const angle = bot.entity.yaw + Math.PI / 2
        const tx = Math.round(o.position.x + Math.cos(angle) * 2)
        const tz = Math.round(o.position.z + Math.sin(angle) * 2)
        try { await go(new goals.GoalNearXZ(tx, tz, 1)) } catch (e) {   }
        await bot.lookAt(o.position.offset(0, 1.6, 0))
        await sleep(400 + Math.random() * 400)
      }
    } else if (action === 'gift') {
      const items = bot.inventory.items().filter(i => i.count > 1)
      if (items.length && Math.random() < 0.3) {
        const item = pickOne(items)
        await bot.toss(item.type, null, 1)
        await bot.lookAt(o.position.offset(0, 1.6, 0))
        await sleep(500 + Math.random() * 500)
      } else {
        for (let i = 0; i < 3; i++) {
          const yaw = o.position.yawTo(bot.entity.position) + (Math.random() - 0.5) * 1.5
          bot.look(yaw, (Math.random() - 0.5) * 0.5, true)
          await sleep(800 + Math.random() * 1200)
        }
      }
    } else {
      for (let i = 0; i < 3; i++) {
        const yaw = o.position.yawTo(bot.entity.position) + (Math.random() - 0.5) * 1.5
        bot.look(yaw, (Math.random() - 0.5) * 0.5, true)
        await sleep(800 + Math.random() * 1200)
      }
    }
    return 'ok'
  },
}

async function autonomyTick() {
  if (!pers.autonomy || !mcData || !bot.entity || autoBusy) return
  if (userTasks > 0 || fighting || guardOn || followOn || hunting || eating) return
  if (Date.now() - lastActivity < IDLE_MS) return
  autoBusy = true
  const act = chooseActivity()
  currentAct = act
  stopAll()
  const id = taskId
  healthMin = bot.health
  let ok = true, why = ''
  try {
    if (Date.now() - lastRemark > 40000) { say(pickOne(REMARKS[act])); lastRemark = Date.now() }
    log('Freizeit: ' + DE_ING[act])
    autoRun = true
    const res = await ACT[act](id)
    if (act === 'hunting' && /^Nichts/.test(String(res))) throw new Error('keine Tiere in der Nähe')
  } catch (e) {
    if (e.message === 'abgebrochen') { autoBusy = false; autoRun = false; currentAct = ''; return }
    ok = false; why = e.message
  }
  if (id === taskId) {
    const danger = healthMin <= 6
    pers.history.push({ act, ok: ok && !danger, t: Date.now() })
    if (pers.history.length > 40) pers.history.shift()
    pers.done++
    if (danger) { adjust(act, -0.1, 'war gefährlich'); say(act === 'mining' ? 'Das war mir zu gefährlich da unten.' : 'Autsch, das war gefährlich.') }
    else if (ok) adjust(act, 0.04, 'hat Spaß gemacht')
    else adjust(act, /keine|nicht/.test(why) ? -0.03 : -0.05, 'hat nicht geklappt: ' + why)
    if (!ok && Date.now() - lastRemark > 15000) { say('Hmm, das hat nicht geklappt.'); lastRemark = Date.now() }
  }
  currentAct = ''
  autoBusy = false
  autoRun = false
  lastActivity = Date.now()
}

function idleBehavior() {
  if (!bot.entity || fighting || guardOn || followOn || hunting || eating || autoBusy || !pers.autonomy) return
  if (userTasks > 0) return

  const now = Date.now()
  const o = owner()
  const distToOwner = o ? o.position.distanceTo(bot.entity.position) : 999

  if (distToOwner < 10 && !bot.pathfinder.isMoving()) {
    if (Math.random() < 0.02) {
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 2
      const pitch = (Math.random() - 0.5) * 0.8
      bot.look(yaw, pitch, true)
    }

    if (Math.random() < 0.003 && bot.entity.onGround) {
      bot.setControlState('jump', true)
      setTimeout(() => bot.setControlState('jump', false), 50 + Math.random() * 100)
    }

    if (distToOwner < 5 && Math.random() < 0.01) {
      bot.lookAt(o.position.offset(0, 1.6, 0), true)
    }

    if (Math.random() < 0.008) {
      const yaw = bot.entity.yaw + (Math.random() - 0.5) * 1.5
      const pitch = (Math.random() - 0.5) * 0.6
      bot.look(yaw, pitch, true)
    }

    if (Math.random() < 0.002) {
      bot.look(bot.entity.yaw, 0.9, true)
      setTimeout(() => bot.look(bot.entity.yaw, 0, true), 500 + Math.random() * 800)
    }

    if (Math.random() < 0.001 && bot.entity.onGround) {
      bot.setControlState('sneak', true)
      setTimeout(() => bot.setControlState('sneak', false), 1000 + Math.random() * 2000)
    }

    if (Math.random() < 0.005) {
      const interesting = Object.values(bot.entities).filter(e =>
        e && e.position && e.position.distanceTo(bot.entity.position) < 10 &&
        (e.type === 'mob' || e.type === 'passive' || e.name === 'item' || e.type === 'hostile')
      )
      if (interesting.length) {
        const target = interesting[Math.floor(Math.random() * interesting.length)]
        bot.lookAt(target.position.offset(0, target.height * 0.7, 0), true)
      }
    }
  }

  if (bot.pathfinder.isMoving() && Math.random() < 0.005 && bot.entity.onGround) {
    bot.setControlState('jump', true)
    setTimeout(() => bot.setControlState('jump', false), 50 + Math.random() * 100)
  }

  if (bot.pathfinder.isMoving() && Math.random() < 0.001) {
    bot.setControlState('sneak', true)
    setTimeout(() => bot.setControlState('sneak', false), 500 + Math.random() * 1000)
  }
}

setInterval(() => { try { idleBehavior() } catch (e) { } }, 500)
setInterval(() => { autonomyTick().catch(() => { autoBusy = false }) }, 3000)

function likesText() {
  const top = ACTS.slice().sort((a, b) => pers.likes[b] - pers.likes[a])
  let t = `Am liebsten mag ich ${DE_ACT[top[0]]} und ${DE_ACT[top[1]]}. Wenig Lust habe ich auf ${DE_ACT[top[top.length - 1]]}. ` +
    `Mein Lieblingserz ist ${ORE_DE[pers.favOre]}, meine Lieblingsblume ${FLOWER_DE[pers.favFlower] || pers.favFlower}.`
  const ch = ACTS.map((a) => [a, pers.likes[a] - (pers.initial ? pers.initial[a] : pers.likes[a])]).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))[0]
  if (ch && Math.abs(ch[1]) >= 0.08) t += ` Seit ich hier bin, mag ich ${DE_ACT[ch[0]]} ${ch[1] > 0 ? 'mehr' : 'weniger'}.`
  if (pers.places && pers.places.cave) t += ` Ich kenne eine Höhle bei ${pers.places.cave.join(' ')}.`
  t += pers.autonomy ? '' : ' Im Moment warte ich auf deine Befehle.'
  return t
}
function setAutonomy(on) {
  pers.autonomy = !!on; savePers(); lastActivity = Date.now()
  if (!on) { if (autoBusy) stopAll() }
  return on ? 'Okay, wenn du nichts sagst, mache ich eigene Sachen.' : 'Okay, ich warte ab jetzt auf deine Befehle.'
}
function feedback(good) {
  const h = pers.history[pers.history.length - 1]
  if (!h || Date.now() - h.t > 5 * 60000) return good ? 'Danke!' : 'Okay, ich versuche es besser.'
  adjust(h.act, good ? 0.08 : -0.1, good ? 'Lob' : 'Tadel')
  if (!good && autoBusy) stopAll()
  return good ? `Danke! Dann mache ich ${DE_ACT[h.act]} öfter.` : `Okay, ${DE_ACT[h.act]} lasse ich erstmal.`
}

const ACTIONS = {
  come: async (id) => come(id),
  follow: async () => follow(),
  collect: async (id, a) => collect(id, a.target, a.count),
  attack: async (id, a) => attack(id, a.target),
  give: async (id, a) => give(id, a.item, a.count),
  craft: async (id, a) => craft(id, a.item, a.count),
  build: async (id, a) => build(id, a.shape, a.size, a.material),
  cave: async (id) => caveAction(id),
  likes: async () => likesText(),
  autonomy: async (id, a) => setAutonomy(a.on !== false),
  feedback: async (id, a) => feedback(a.good !== false),
  guard: async () => guardMe(),
  gear: async () => gearCheck(),
  equip: async (id, a) => equipByWord(a.item),
  eat: async () => { await eatNow(); return null },
  inventory: async () => inventory(),
  status: async () => status(),
  chat: async (id, a) => { bot.chat(String(a.msg || '')); return null },
  setowner: async (id, a) => { ownerName = a.name; return 'Besitzer: ' + a.name },
}

let buf = ''
process.stdin.on('data', (d) => {
  buf += d.toString()
  let i
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i).trim()
    buf = buf.slice(i + 1)
    if (line) handle(line)
  }
})
process.stdin.on('end', () => process.exit(0))

async function handle(line) {
  let cmd
  try { cmd = JSON.parse(line) } catch (e) { return log('ungültiger Befehl') }
  if (cmd.cmd === 'stop') { stopAll(); lastActivity = Date.now(); return out({ type: 'done', ok: true, msg: 'Gestoppt.' }) }
  if (cmd.cmd === 'quit') { savePers(); bot.quit(); return }
  const fn = ACTIONS[cmd.cmd]
  if (!fn) return out({ type: 'done', ok: false, msg: 'Unbekannter Befehl: ' + cmd.cmd })
  const info = ['inventory', 'status', 'chat', 'setowner', 'likes', 'autonomy', 'feedback'].includes(cmd.cmd)
  if (!info) { stopAll(); userTasks++; currentAct = ''; autoRun = false }

  const reactionDelay = 100 + Math.random() * 500
  await sleep(reactionDelay)

  const id = taskId
  try {
    const msg = await fn(id, cmd)
    if (id === taskId && msg) out({ type: 'done', ok: true, msg })
  } catch (e) {
    if (e.message !== 'abgebrochen') out({ type: 'done', ok: false, msg: e.message })
  } finally {
    if (!info) { userTasks = Math.max(0, userTasks - 1); lastActivity = Date.now() }
  }
}

process.on('uncaughtException', (e) => log('Interner Fehler: ' + e.message))
process.on('unhandledRejection', (e) => log('Interner Fehler: ' + (e && e.message)))
'''


def _say(jarvis, text):
    f = getattr(jarvis, "say", None)
    if f:
        f(text)


def _hidden():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def setup(jarvis):
    node = shutil.which("node")
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not node or not npm:
        jarvis.log("Minecraft: Node.js fehlt. Kostenlos von nodejs.org installieren (LTS), danach Jarvis neu starten.")
        _say(jarvis, "Mir fehlt Node Punkt J S.")
        return None
    os.makedirs(WORK_DIR, exist_ok=True)
    with open(os.path.join(WORK_DIR, "bot.js"), "w", encoding="utf-8") as f:
        f.write(BOT_JS.lstrip("\n"))
    if not os.path.isdir(os.path.join(WORK_DIR, "node_modules", "mineflayer-pathfinder")):
        jarvis.log("Minecraft: richte den Bot ein (einmalig, ca. 1-2 Minuten, braucht Internet) ...")
        try:
            if not os.path.exists(os.path.join(WORK_DIR, "package.json")):
                subprocess.run([npm, "init", "-y"], cwd=WORK_DIR, capture_output=True, timeout=120,
                               creationflags=_hidden())
            r = subprocess.run([npm, "install", "--no-audit", "--no-fund", "mineflayer",
                                "mineflayer-pathfinder", "vec3"], cwd=WORK_DIR, capture_output=True,
                               text=True, errors="replace", timeout=900, creationflags=_hidden())
        except Exception as e:
            jarvis.log(f"Minecraft: Installation fehlgeschlagen: {e}")
            return None
        if r.returncode != 0:
            jarvis.log("Minecraft: npm install fehlgeschlagen:\n" + (r.stderr or r.stdout)[-400:])
            return None
        jarvis.log("Minecraft: Bot eingerichtet.")
    return node


def scan_lan(timeout=6.0):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", 4445))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                     struct.pack("4sl", socket.inet_aton("224.0.2.60"), socket.INADDR_ANY))
        s.settimeout(1.0)
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                data, addr = s.recvfrom(1024)
            except socket.timeout:
                continue
            m = re.search(rb"\[AD\](\d+)\[/AD\]", data)
            if m:
                host = addr[0]
                try:
                    if host.startswith("127.") or host in socket.gethostbyname_ex(socket.gethostname())[2]:
                        host = "localhost"
                except OSError:
                    pass
                return host, int(m.group(1))
    except OSError:
        return None
    finally:
        s.close()
    return None


def port_from_log():
    path = os.path.join(os.environ.get("APPDATA", ""), ".minecraft", "logs", "latest.log")
    try:
        if time.time() - os.path.getmtime(path) > 6 * 3600:
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            hits = re.findall(r"(?:Started serving on|Local game hosted on port)\s+(\d{4,5})", f.read())
        return int(hits[-1]) if hits else None
    except OSError:
        return None


def stop_bot():
    p = _st["proc"]
    _st["ready"] = False
    _st["queue"] = []
    if p and p.poll() is None:
        try:
            p.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
            p.stdin.flush()
            p.wait(timeout=3)
        except Exception:
            p.kill()
    _st["proc"] = None


def send(obj):
    p = _st["proc"]
    if not p or p.poll() is not None:
        return False
    with _st["lock"]:
        try:
            p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            p.stdin.flush()
            return True
        except Exception:
            return False


def send_next():
    if _st["queue"]:
        send(_st["queue"].pop(0))


def on_event(jarvis, ev):
    t = ev.get("type")
    msg = ev.get("msg", "")
    if t == "spawn":
        _st["ready"] = True
        jarvis.log(f"Minecraft: Bot ist in der Welt (Version {ev.get('version')})"
                   + (f", Besitzer: {ev.get('owner')}" if ev.get("owner") else "") + ".")
        _say(jarvis, "Ich bin in deiner Welt.")
    elif t == "done":
        jarvis.log(("Minecraft: " if ev.get("ok") else "Minecraft (Fehler): ") + msg)
        _say(jarvis, msg)
        if ev.get("ok"):
            send_next()
        else:
            _st["queue"] = []
    elif t == "log":
        jarvis.log("Minecraft: " + msg)
    elif t == "event":
        jarvis.log("Minecraft: " + msg)
        _say(jarvis, msg)
    elif t == "chat":
        m = re.match(r"^\s*(?:jarvis[ ,:]*|!)\s*(.+)$", ev.get("msg", ""), re.I)
        if m:
            jarvis.log(f"Minecraft-Chat von {ev.get('user')}: {m.group(1)}")
            threading.Thread(target=do_command, args=(jarvis, m.group(1)), daemon=True).start()
    elif t == "msa":
        jarvis.log(f"Minecraft: Microsoft-Anmeldung für den Bot: öffne {ev.get('url')} und gib den Code {ev.get('code')} ein "
                   "(mit dem Konto, das der Bot benutzen soll - NICHT dein Haupt-Konto, das gerade spielt).")
        _say(jarvis, "Bitte melde den Bot mit einem Microsoft Konto an. Die Seite öffnet sich, der Code steht im Log.")
        try:
            import webbrowser
            webbrowser.open(ev.get("url") or "https://www.microsoft.com/link")
        except Exception:
            pass
    elif t == "end":
        _st["ready"] = False
        _st["queue"] = []
        if "unverified_username" in msg:
            try:
                os.makedirs(WORK_DIR, exist_ok=True)
                open(os.path.join(WORK_DIR, "microsoft.flag"), "w").write("1")
            except OSError:
                pass
            jarvis.log("Minecraft: Deine LAN-Welt ist 'online' (echte Konten) und lässt keinen Spieler ohne Konto herein. "
                       "Lösung: der Bot braucht ein eigenes Minecraft-Konto (ein zweites, nicht das, mit dem du spielst). "
                       "Sag nochmal 'Jarvis Minecraft komm in meine Welt': dann meldet sich der Bot einmalig per Microsoft-Code an. "
                       "Ohne zweites Konto: Welt auf einem Server mit online-mode=false spielen.")
            _say(jarvis, "Der Bot braucht ein eigenes Minecraft Konto. Sag nochmal komm in meine Welt, dann melde ich ihn an.")
            return
        jarvis.log("Minecraft: " + msg)
        _say(jarvis, "Ich bin nicht mehr in der Welt.")


def reader(jarvis, proc):
    for line in proc.stdout:
        try:
            on_event(jarvis, json.loads(line))
        except ValueError:
            if line.strip():
                jarvis.log("Minecraft: " + line.strip()[:200])
    if proc is _st["proc"]:
        _st["ready"] = False


def err_reader(jarvis, proc):
    for line in proc.stderr:
        if line.strip():
            jarvis.log("Minecraft-Bot: " + line.strip()[:300])


def join(jarvis, text):
    node = setup(jarvis)
    if not node:
        return
    stop_bot()
    port = None
    m = re.search(r"\b(?:port|auf)\s*(\d{4,5})\b", text, re.I) or re.search(r"\b(\d{4,5})\b", text)
    host = "localhost"
    if m:
        port = int(m.group(1))
    else:
        jarvis.log("Minecraft: suche deine LAN-Welt ...")
        found = scan_lan()
        if found:
            host, port = found
        else:
            port = port_from_log()
    if not port:
        jarvis.log('Minecraft: keine LAN-Welt gefunden. In Minecraft: Esc -> "Im LAN öffnen" -> Starten. '
                   'Dann nochmal, oder mit Port aus dem Chat: "Jarvis Minecraft komm in meine Welt Port 54321".')
        _say(jarvis, "Ich finde keine LAN Welt.")
        return
    jarvis.log(f"Minecraft: verbinde mit {host}:{port} als '{BOT_NAME}' ...")
    args = [node, "bot.js", host, str(port), BOT_NAME] + ([MC_VERSION] if MC_VERSION else [])
    try:
        env = dict(os.environ, JARVIS_PERS=os.path.join(WORK_DIR, "persoenlichkeit.json"))
        if IDLE_SEKUNDEN:
            env["JARVIS_IDLE"] = str(IDLE_SEKUNDEN)
        use_ms = MC_AUTH == "microsoft" or os.path.exists(os.path.join(WORK_DIR, "microsoft.flag"))
        if use_ms:
            env["JARVIS_MC_AUTH"] = "microsoft"
            env["JARVIS_MC_AUTHDIR"] = os.path.join(WORK_DIR, "auth")
        proc = subprocess.Popen(args, cwd=WORK_DIR, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                bufsize=1, creationflags=_hidden(), env=env)
    except Exception as e:
        jarvis.log(f"Minecraft: Bot konnte nicht gestartet werden: {e}")
        return
    _st["proc"] = proc
    threading.Thread(target=reader, args=(jarvis, proc), daemon=True).start()
    threading.Thread(target=err_reader, args=(jarvis, proc), daemon=True).start()
    for _ in range(300 if use_ms else 40):
        if _st["ready"] or proc.poll() is not None:
            break
        time.sleep(0.5)
    if not _st["ready"]:
        jarvis.log("Minecraft: Der Bot ist nicht beigetreten. Läuft die LAN-Welt noch? Passt die Version "
                   "(MC_VERSION oben in minecraft.py)? Meldungen stehen oben im Log.")


FAST = [
    (re.compile(r"^(?:was\s+machst\s+du\s+(?:so\s+)?(?:gerne|am\s+liebsten|in\s+deiner\s+freizeit)|was\s+(?:magst|spielst)\s+du|was\s+macht\s+dir\s+spa(?:ß|ss)|"
                 r"deine\s+(?:vorlieben|hobbys?|hobbies|persönlichkeit|interessen)|erzähl\w*\s+(?:mir\s+)?(?:was\s+)?(?:von|über)\s+dich|wie\s+bist\s+du)", re.I),
     {"cmd": "likes"}),
    (re.compile(r"\b(?:sei|spiel|mach|handle)\w*\s+(?:mal\s+)?(?:selbst?st?ändig|frei|eigenständig|wie\s+du\s+(?:willst|möchtest))|"
                r"\bmach\s+(?:mal\s+)?(?:was|etwas)\s+du\s+(?:willst|möchtest)|\bspiel\s+(?:mal\s+)?(?:selbst|allein\w*)|\bfreizeit\s+(?:an|ein)\b|"
                r"\bhab\s+spa(?:ß|ss)\b", re.I), {"cmd": "autonomy", "on": True}),
    (re.compile(r"\b(?:warte|hör)\w*\s+auf\s+(?:meine\s+)?(?:befehle|anweisungen|kommandos)|\bsei\s+(?:mal\s+)?(?:brav|gehorsam)|"
                r"\bnicht\s+mehr\s+(?:selbst?st?ändig|alleine)|\bkeine\s+freizeit|\bfreizeit\s+aus\b|\bnur\s+auf\s+befehl", re.I),
     {"cmd": "autonomy", "on": False}),
    (re.compile(r"^(?:gut\s+gemacht|sehr\s+gut|super|toll|prima|klasse|bravo|das\s+(?:war|ist)\s+(?:gut|toll|super|schön)|"
                r"mach\s+(?:das|so\s*(?:was)?)\s+(?:öfter|mehr|weiter)|das\s+gefällt\s+mir|weiter\s+so)\W*$", re.I), {"cmd": "feedback", "good": True}),
    (re.compile(r"^(?:lass\s+das|das\s+(?:war|ist)\s+(?:nicht\s+gut|schlecht|doof|dumm|blöd)|mach\s+das\s+nicht\s+(?:mehr|nochmal|noch\s?mal)|"
                r"nicht\s+schön|schlecht)\W*$", re.I), {"cmd": "feedback", "good": False}),
    (re.compile(r"^(?!.*\b(?:eisen|kohle|gold|diamant\w*|kupfer|redstone|lapis)\b)(?=.*\b(?:höhle\w*|stollen|bergwerk)\b)"
                r"(?=.*\b(?:such\w*|find\w*|geh\w*|lauf\w*|erkund\w*)\b)", re.I), {"cmd": "cave"}),
    (re.compile(r"^was\s+machst\s+du\s+(?:gerade|jetzt|da)\b", re.I), {"cmd": "status"}),
    (re.compile(r"^(?:stopp?\w*|halt\w*|hör\s+auf|abbrech\w*|lass\s+(?:es|das)\s+sein)\b", re.I), {"cmd": "stop"}),
    (re.compile(r"^(?:komm\w*(?:\s+(?:bitte\s+)?(?:her|zu\s+mir|hierher|mal))*|zu\s+mir|her\s+zu\s+mir)\W*$", re.I),
     {"cmd": "come"}),
    (re.compile(r"\bfolg\w*\s+mir\b|^folge\b|\bbegleit\w*", re.I), {"cmd": "follow"}),
    (re.compile(r"\b(?:beschütz\w*|bewach\w*|verteidig\w*|pass\s+auf\s+mich\s+auf|kämpf\w*\s+für\s+mich)", re.I), {"cmd": "guard"}),
    (re.compile(r"^(?:rüste\w*\s+dich|ausrüst\w*|was\s+(?:brauchst|fehlt)\w*|brauchst\s+du)", re.I), {"cmd": "gear"}),
    (re.compile(r"^(?:iss|ess\w*)\b", re.I), {"cmd": "eat"}),
    (re.compile(r"\binventar\b|\brucksack\b|was\s+(?:hast|trägst)\s+du", re.I), {"cmd": "inventory"}),
    (re.compile(r"^(?:status|wie\s+geht|wo\s+bist|leben)\b", re.I), {"cmd": "status"}),
]


def plan(jarvis, text):
    if not (jarvis._ollama_up() or jarvis.start_ollama()):
        return []
    jarvis.busy = True
    try:
        ctx = ('\nThe player\'s previous task was: ' + json.dumps(_st['last'], ensure_ascii=False)) if _st.get('last') else ''
        ans = jarvis._ollama(PLAN_SYSTEM + ctx, text)
    except Exception as e:
        jarvis.log(f"Minecraft: Ollama-Fehler: {e}")
        return []
    finally:
        jarvis.busy = False
    ans = re.sub(r"<think>.*?</think>", "", ans, flags=re.S)
    i, j = ans.find("{"), ans.rfind("}")
    if i < 0 or j < i:
        return []
    try:
        data = json.loads(ans[i:j + 1])
    except ValueError:
        return []
    steps = data.get("steps") if isinstance(data, dict) else None
    ok = {"collect", "attack", "give", "craft", "build", "come", "follow", "stop", "inventory", "status", "chat",
          "guard", "gear", "equip", "eat", "cave", "likes", "autonomy", "feedback"}
    return [s for s in (steps or []) if isinstance(s, dict) and s.get("cmd") in ok][:6]


def update_bot(jarvis):
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm or not os.path.isdir(WORK_DIR):
        jarvis.log("Minecraft: Bot ist noch nicht eingerichtet (erst einmal joinen).")
        return
    stop_bot()
    jarvis.log("Minecraft: aktualisiere mineflayer ...")
    try:
        r = subprocess.run([npm, "install", "--no-audit", "--no-fund", "mineflayer@latest", "mineflayer-pathfinder@latest"],
                           cwd=WORK_DIR, capture_output=True, text=True, errors="replace", timeout=900, creationflags=_hidden())
        ok = r.returncode == 0
    except Exception as e:
        jarvis.log(f"Minecraft: Aktualisierung fehlgeschlagen: {e}")
        return
    jarvis.log("Minecraft: Aktualisierung fertig." if ok else "Minecraft: npm-Fehler: " + (r.stderr or r.stdout)[-300:])
    _say(jarvis, "Der Bot ist aktualisiert." if ok else "Die Aktualisierung hatte Fehler.")


REPEAT = re.compile(r"^(?:nochmal|noch\s?mal|das\s+gleiche(?:\s+nochmal)?|wiederhole(?:\s+das)?|weiter|mach\s+weiter|mehr(?:\s+davon)?|"
                    r"noch\s+(?P<n>\d+)(?:\s+\w+)?)\W*$", re.I)
INFO = {"stop", "inventory", "status", "chat", "setowner", "likes", "autonomy", "feedback"}


ITEM_DE = {"holz": "log", "baum": "log", "bäume": "log", "stamm": "log", "stämme": "log", "baumstämme": "log", "stein": "stone",
           "steine": "stone", "bruchstein": "stone", "bruchsteine": "stone", "erde": "dirt", "dreck": "dirt", "sand": "sand",
           "kies": "gravel", "kohle": "coal_ore", "eisen": "iron_ore", "eisenerz": "iron_ore", "gold": "gold_ore",
           "golderz": "gold_ore", "diamant": "diamond_ore", "diamanten": "diamond_ore", "kupfer": "copper_ore",
           "redstone": "redstone_ore", "lapis": "lapis_ore", "blumen": "poppy", "mohn": "poppy", "löwenzahn": "dandelion"}
COLLECT_RX = re.compile(r"^(?:(?:kannst\s+du|könntest\s+du|bitte|mal)\s+)*(?:samm\w*|hol\w*|besorg\w*|farm\w*|grab\w*|schlag\w*|fäll\w*)\s+"
                        r"(?:mir\s+)?(?:bitte\s+)?(?:(?P<n>\d+|\w+)\s+)?(?P<w>[a-zäöüß]+?)(?:\s+(?:ab|zusammen|bitte|mal|für\s+mich))?\W*$", re.I)


def schnell_sammeln(t):
    m = COLLECT_RX.match(t.strip())
    if not m:
        return None
    w = (m.group("w") or "").lower()
    n = m.group("n")
    if w not in ITEM_DE and n and n.lower() in ITEM_DE:
        return None
    if w not in ITEM_DE:
        return None
    cnt = int(n) if n and n.isdigit() else NUMS_DE.get((n or "").lower(), 8 if not n else None)
    if cnt is None:
        return None
    return {"cmd": "collect", "target": ITEM_DE[w], "count": cnt}


NUMS_DE = {"ein": 1, "eine": 1, "einen": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8,
           "neun": 9, "zehn": 10, "zwanzig": 20, "dreißig": 30, "fünfzig": 50, "hundert": 100, "paar": 5, "ein paar": 5, "viel": 30, "viele": 30}


def _merke(steps):
    steps = [dict(x) for x in steps if x.get("cmd") not in INFO]
    if steps:
        _st["last"] = steps


def wiederhole(jarvis, t):
    last = _st.get("last")
    if not last:
        jarvis.log("Minecraft: Ich weiß nicht, was ich wiederholen soll. Sag mir erst eine Aufgabe.")
        return True
    m = REPEAT.match(t)
    steps = [dict(x) for x in last]
    if steps[0].get("cmd") == "collect":
        n = int(m.group("n")) if m.group("n") else None
        old = steps[0].get("count") or 5
        steps[0]["count"] = n or (old * 2 if re.match(r"^mehr", t, re.I) else old)
    jarvis.log("Minecraft: wiederhole: " + steps[0].get("cmd", "?"))
    _st["queue"] = steps[1:]
    send(steps[0])
    return True


def do_command(jarvis, text):
    t = text.strip()
    if re.match(r"^(?:starten|start|öffnen|öffne|aufmachen)\W*$", t, re.I):
        jarvis.open_target("minecraft")
        return
    if re.search(r"\b(?:geh\s+raus|verlass\w*|verschwind\w*|verbindung\s+trennen|bot\s+(?:beenden|aus|stoppen)|tschüss)\b",
                 t, re.I):
        stop_bot()
        jarvis.log("Minecraft: Bot hat die Welt verlassen.")
        return
    if re.search(r"\baktualisier\w*|\bupdate\w*", t, re.I):
        update_bot(jarvis)
        return
    if re.search(r"\b(?:join\w*|betritt|betrete|verbind\w*|bot\s+starten|komm\s+rein|"
                 r"(?:komm|geh|spawn)\w*\s+(?:in|auf|zu)\s+(?:meine\w*\s+|die\s+)?(?:welt|spiel|server|lan)\w*)", t, re.I):
        join(jarvis, t)
        return
    m = re.search(r"ich\s+(?:heiße|heisse|bin)\s+(\w+)", t, re.I)
    if m:
        if send({"cmd": "setowner", "name": m.group(1)}):
            jarvis.log(f"Minecraft: Besitzer ist jetzt {m.group(1)}.")
        return
    if not (_st["proc"] and _st["proc"].poll() is None and _st["ready"]):
        jarvis.log('Minecraft: Der Bot ist nicht in der Welt. Sag: "Jarvis Minecraft komm in meine Welt".')
        _say(jarvis, "Der Bot ist nicht in der Welt.")
        return
    me = re.match(r"^(?:nimm|nehm\w*|equip\w*)\s+(?:dein\w*\s+|das\s+|den\s+|die\s+)?(\w+)\W*$", t, re.I)
    if me:
        send({"cmd": "equip", "item": me.group(1)})
        return
    if REPEAT.match(t):
        wiederhole(jarvis, t)
        return
    sc = schnell_sammeln(t)
    if sc:
        _merke([sc])
        send(sc)
        return
    mehrere = re.search(r"\b(?:und|dann|danach|anschließend|außerdem)\b|,", t, re.I)
    for rx, cmd in ([] if mehrere else FAST):
        if rx.search(t):
            if cmd["cmd"] == "stop":
                _st["queue"] = []
            _merke([cmd])
            send(dict(cmd))
            return
    jarvis.log("Minecraft: verstehe den Befehl ...")
    steps = plan(jarvis, t)
    if not steps:
        jarvis.log("Minecraft: Das habe ich nicht verstanden. Beispiele: 'sammle 20 Holz', 'baue ein Haus', "
                   "'greif die Zombies an'.")
        _say(jarvis, "Das habe ich nicht verstanden.")
        return
    jarvis.log("Minecraft: " + " -> ".join(s["cmd"] + (" " + str(s.get("target") or s.get("item") or s.get("shape") or "")).rstrip()
                                           for s in steps))
    _st["queue"] = steps[1:]
    _merke(steps)
    send(steps[0])


def _cmd(jarvis, m, text):
    cmd = _cmd_of(m, text)
    cmd = re.sub(MC, " ", cmd, count=1, flags=re.I).strip(" ,.:;")
    threading.Thread(target=do_command, args=(jarvis, cmd), daemon=True).start()


def _cmd_of(m, text):
    try:
        return text[m.start("cmd"):].strip()
    except Exception:
        return m.group("cmd")


def register(jarvis):
    _st["jarvis"] = jarvis
    jarvis.commands.insert(0, (re.compile(
        r"^(?!(?:öffne|öffnen|starte|start|wechsle|wechsel|gehe|fokussiere|suche|google|mach auf|frag\w*|"
        r"schreib\w*|diktiere|tippe|erklär\w*|erzähl\w*)\b)"
        r"(?=.*\b" + MC + r"\b)(?P<cmd>.+)$", re.I), _cmd))
    jarvis.log('Minecraft-Plugin bereit: "Jarvis Minecraft komm in meine Welt" (LAN-Welt vorher öffnen)')