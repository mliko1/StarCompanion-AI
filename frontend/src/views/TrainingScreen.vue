<template>
  <div class="screen">
    <div class="screen-head">
      <div>
        <h1>训练大屏</h1>
        <p>实时摄像头画面与识别状态，跟随训练页同步</p>
      </div>
      <div class="head-btns">
        <el-tag v-if="status && status.state !== 'idle'" :type="stateType" effect="dark" size="large">{{ stateText }}</el-tag>
        <el-button size="small" @click="toggleFullscreen">{{ isFullscreen ? '退出全屏' : '全屏显示' }}</el-button>
        <el-button size="small" @click="closeWindow">关闭大屏</el-button>
      </div>
    </div>

    <div class="screen-body">
      <div class="video-area">
        <img v-if="cameraRunning && !cameraImageError" :src="streamUrl" class="video"
             alt="摄像头实时画面" @error="onCameraImageError" />
        <div v-else class="video placeholder">
          <div class="ph-icon">摄像头</div>
          <p>{{ cameraError || (cameraImageError ? '摄像头画面暂不可用，请检查连接' : '摄像头启动中，请稍候…') }}</p>
        </div>
        <div v-if="status && status.state !== 'idle'" class="video-overlay">
          <div class="overlay-top">
            <span class="ov-task">{{ status.task_name || '当前训练' }}</span>
            <span v-if="status.plan_mode" class="ov-plan">
              第 {{ (status.plan_index || 0) + 1 }}/{{ (status.plan_tasks || []).length }} 个动作
              · {{ (status.plan_results || []).length }}/{{ status.plan_total }} 轮
            </span>
          </div>
          <div v-if="status.plan_mode" class="ov-progress">
            <el-progress :percentage="planPercent" :stroke-width="6" :show-text="false" />
          </div>
        </div>
      </div>

      <div class="info-panel">
        <div class="info-block">
          <h3>当前训练</h3>
          <template v-if="status && status.state !== 'idle'">
            <p><span>任务</span><b>{{ status.task_name || '—' }}</b></p>
            <p v-if="status.target_action"><span>目标动作</span><b>{{ status.target_action }}</b></p>
            <p v-if="status.target_object"><span>目标物品</span><b>{{ status.target_object }}</b></p>
            <p><span>当前识别</span>
              <b>{{ status.current_action || '无' }}</b>
              <el-tag v-if="status.detected_now" type="success" size="small">已命中</el-tag>
            </p>
            <p v-if="status.task_type === 'skill'"><span>当前步骤</span><b>{{ stepName(status.current_step) }}</b></p>
            <p v-if="status.task_type === 'skill'"><span>交互状态</span><b>{{ status.current_interaction || '—' }}</b></p>
          </template>
          <p v-else class="empty">尚未开始训练</p>
        </div>

        <div v-if="status && status.task_type === 'skill' && status.completed_steps" class="info-block">
          <h3>步骤完成情况</h3>
          <div class="steps">
            <span v-for="(s, i) in stepList" :key="s" class="step-chip"
                  :class="{ done: status.completed_steps.includes(s), current: status.current_step === s }">
              {{ i + 1 }}. {{ stepName(s) }}
            </span>
          </div>
        </div>

        <div class="info-block">
          <h3>训练控制</h3>
          <div class="control-btns">
            <el-button type="success" :disabled="state !== 'running'" @click="pause">暂停</el-button>
            <el-button type="primary" :disabled="state !== 'paused'" @click="resume">恢复</el-button>
            <el-button type="danger" :disabled="state !== 'running' && state !== 'paused'" @click="stop">结束训练</el-button>
          </div>
          <p class="tip">完成后请回到「报告」栏目查看专业分析报告。</p>
        </div>

        <div v-if="status && status.events && status.events.length" class="info-block">
          <h3>最近事件</h3>
          <ul class="events">
            <li v-for="(e, i) in status.events.slice(-6).reverse()" :key="i">
              <span class="ev-time">{{ fmtTime(e.timestamp) }}</span>
              {{ e.event_name || e.event_type || '训练事件' }}
            </li>
          </ul>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'
import { createVisibilityPoll } from '../poll'

const status = ref(null)
const streamUrl = '/api/camera/stream_pose'
const isFullscreen = ref(false)

const STEP_MAP = {
  find_toy: '寻找玩具', approach_toy: '接近玩具', pick_toy: '拿起玩具',
  move_toy: '移动玩具', place_toy: '放入收纳盒',
}
const stepList = ['find_toy', 'approach_toy', 'pick_toy', 'move_toy', 'place_toy']
function stepName(s) { return STEP_MAP[s] || s || '—' }

const state = computed(() => status.value ? status.value.state : 'idle')
const stateType = computed(() => ({
  running: 'success', paused: 'warning', done: 'success', aborted: 'danger', idle: 'info',
}[state.value] || 'info'))
const stateText = computed(() => ({
  running: '训练中', paused: '已暂停', done: '已完成', aborted: '已结束', idle: '空闲',
}[state.value] || state.value))
const cameraRunning = computed(() => status.value && status.value.camera && status.value.camera.running)
watch(cameraRunning, (running) => { if (running) cameraImageError.value = false })
const cameraError = ref('')
const cameraImageError = ref(false)
let disposed = false
let refreshInFlight = false
let ensureCameraInFlight = false
const planPercent = computed(() => {
  const s = status.value
  if (!s || !s.plan_mode || !s.plan_total) return 0
  return Math.min(100, Math.round((s.plan_results || []).length / s.plan_total * 100))
})

function fmtTime(ts) {
  if (ts == null || ts === '') return ''
  const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleTimeString('zh-CN', { hour12: false })
}

function onCameraImageError() {
  cameraImageError.value = true
}

async function refresh() {
  if (disposed || refreshInFlight) return
  refreshInFlight = true
  try {
    const r = await api.trainingStatus()
    if (!disposed) status.value = r.data
  } catch {
    // 状态轮询偶发失败不影响大屏展示
  } finally {
    refreshInFlight = false
  }
}

async function pause() {
  try { await api.pauseTraining(); ElMessage.success('已暂停训练') }
  catch (e) { ElMessage.error('暂停失败，请检查后端连接') }
  refresh()
}
async function resume() {
  try { await api.resumeTraining(); ElMessage.success('已继续训练') }
  catch (e) { ElMessage.error('恢复失败，请检查后端连接') }
  refresh()
}
async function stop() {
  try {
    await api.stopTraining()
    ElMessage.success('训练已结束，请到报告栏目查看报告')
  } catch (e) { ElMessage.error('结束训练失败，请检查后端连接') }
  refresh()
}

function currentFullscreenElement() {
  return document.fullscreenElement || document.webkitFullscreenElement || null
}

function requestFullscreen(el) {
  const fn = el.requestFullscreen || el.webkitRequestFullscreen || el.msRequestFullscreen
  return fn ? fn.call(el) : Promise.reject(new Error('fullscreen unsupported'))
}

function exitFullscreen() {
  const fn = document.exitFullscreen || document.webkitExitFullscreen || document.msExitFullscreen
  return fn ? fn.call(document) : Promise.reject(new Error('fullscreen unsupported'))
}

async function toggleFullscreen() {
  try {
    if (!currentFullscreenElement()) {
      await requestFullscreen(document.documentElement)
      isFullscreen.value = true
    } else {
      await exitFullscreen()
      isFullscreen.value = false
    }
  } catch {
    ElMessage.warning('浏览器不允许切换全屏，请手动按 F11')
  }
}

function closeWindow() {
  window.close()
  // 浏览器可能拦截脚本关窗（非 window.open 打开的页面）
  setTimeout(() => {
    if (!window.closed) ElMessage.info('请手动关闭此标签页')
  }, 300)
}

async function ensureCamera() {
  if (disposed || ensureCameraInFlight) return
  ensureCameraInFlight = true
  try {
    const s = await api.cameraStatus()
    if (disposed) return
    if (s.data.running) { cameraError.value = ''; return }
    const r = await api.startCamera()
    if (disposed) return
    if (r.data && r.data.ok === false) cameraError.value = r.data.msg || '摄像头启动失败'
    else cameraError.value = ''
    await refresh()
  } catch {
    if (!disposed) cameraError.value = '摄像头启动失败，请检查设备连接'
  } finally {
    ensureCameraInFlight = false
  }
}

function onFsChange() { isFullscreen.value = !!currentFullscreenElement() }

let poll = null
onMounted(() => {
  ensureCamera()
  refresh()
  poll = createVisibilityPoll(refresh, 1000)
  poll.start()
  document.addEventListener('fullscreenchange', onFsChange)
  document.addEventListener('webkitfullscreenchange', onFsChange)
})
onUnmounted(() => {
  disposed = true
  if (poll) poll.stop()
  document.removeEventListener('fullscreenchange', onFsChange)
  document.removeEventListener('webkitfullscreenchange', onFsChange)
})
</script>

<style scoped>
/* 与主站一致的浅色系：--bg #f3f7fc / --surface #fff / --primary #0b63ce */
.screen {
  height: 100vh; height: 100dvh;
  display: flex; flex-direction: column; padding: 18px 22px;
  background: #f3f7fc; color: #26374d;
}
.screen-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.screen-head h1 { font-size: 22px; font-weight: 600; color: #0f172a; letter-spacing: -0.4px; }
.screen-head p { color: #7b8aa0; font-size: 12px; margin-top: 4px; }
.head-btns { display: flex; align-items: center; gap: 10px; }
.screen-body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) 330px; gap: 18px; }
.video-area { position: relative; border-radius: 16px; overflow: hidden; background: #e8eef7; display: flex; align-items: center; justify-content: center; min-height: 0; box-shadow: 0 2px 10px rgba(31, 54, 90, 0.05); }
.video { width: 100%; height: 100%; object-fit: contain; display: block; }
.placeholder { flex-direction: column; gap: 12px; color: #7b8aa0; font-size: 14px; }
.ph-icon { width: 72px; height: 72px; border-radius: 50%; background: #dfe8f6; display: flex; align-items: center; justify-content: center; font-size: 13px; color: #0b63ce; }
.video-overlay { position: absolute; left: 0; right: 0; top: 0; padding: 14px 18px; background: linear-gradient(180deg, rgba(255,255,255,.92), rgba(255,255,255,0)); }
.overlay-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.ov-task { font-size: 18px; font-weight: 700; color: #0f172a; }
.ov-plan { font-size: 13px; color: #4a90e8; }
.ov-progress { margin-top: 8px; }
.info-panel { display: flex; flex-direction: column; gap: 14px; overflow-y: auto; padding-right: 4px; }
.info-block { background: #fff; border: 1px solid rgba(17, 32, 56, 0.06); border-radius: 16px; padding: 14px 16px; box-shadow: 0 2px 10px rgba(31, 54, 90, 0.05); }
.info-block h3 { font-size: 14px; color: #0f172a; margin-bottom: 10px; font-weight: 600; }
.info-block p { display: flex; align-items: center; gap: 8px; font-size: 13px; line-height: 2; color: #4b5568; }
.info-block p span { color: #7b8aa0; min-width: 68px; }
.info-block p b { color: #26374d; font-weight: 600; }
.info-block .empty { color: #7b8aa0; }
.control-btns { display: flex; gap: 8px; flex-wrap: wrap; }
.control-btns .el-button.is-disabled,
.control-btns .el-button.is-disabled:hover {
  background: #eef1f6 !important;
  border-color: #e2e7ef !important;
  color: #a6afbd !important;
  opacity: 1;
  cursor: not-allowed;
}
.tip { margin-top: 10px; font-size: 11px !important; color: #7b8aa0 !important; line-height: 1.6 !important; }
.steps { display: flex; flex-wrap: wrap; gap: 6px; }
.step-chip { padding: 4px 8px; border-radius: 14px; background: #eef5fe; color: #4a90e8; font-size: 11px; }
.step-chip.done { background: #eef8ed; color: #3e7d3e; }
.step-chip.current { background: #e7f0ff; color: #0b63ce; }
.events { list-style: none; font-size: 11px; color: #4b5568; line-height: 1.9; }
.ev-time { color: #7b8aa0; margin-right: 6px; }
@media (max-width: 900px) { .screen-body { grid-template-columns: 1fr; } .info-panel { max-height: 40vh; } }
</style>
