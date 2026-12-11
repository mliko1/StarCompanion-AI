<template>
  <div>
    <h2 class="page-title">训练操作</h2>

    <el-card shadow="never" class="block">
      <template #header>
        <div class="card-head">
          <span>今日推荐训练计划</span>
          <el-button v-if="plan.length" type="success" size="small" round
                     :disabled="state === 'running' || state === 'paused'"
                     @click="startRecommended">
            按推荐开始训练（{{ planReps }} 轮）
          </el-button>
        </div>
      </template>
      <div v-if="plan.length" class="plan-list">
        <div v-for="(p, i) in plan" :key="p.task_id" class="plan-item" @click="pickPlan(p)">
          <span class="plan-no" :class="{ picked: taskId === p.task_id }">{{ i + 1 }}</span>
          <div class="plan-info">
            <div class="plan-name">
              {{ p.name }}
              <el-tag size="small" :type="kindType(p.kind)" effect="light">{{ kindText(p.kind) }}</el-tag>
              <span class="plan-rate">完成率 {{ (p.rate * 100).toFixed(0) }}%</span>
              <el-tag size="small" type="warning" effect="plain" class="plan-reps">训练 {{ p.reps || 1 }} 次</el-tag>
            </div>
            <div class="plan-reason">{{ p.reason }}</div>
          </div>
          <el-button size="small" type="primary" round class="plan-go"
                     :disabled="state === 'running' || state === 'paused'"
                     @click.stop="startOne(p)">开始这项</el-button>
        </div>
      </div>
      <div v-else class="muted">暂无训练记录，点击下方「开始训练」即可开始第一次训练</div>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>选择训练任务</template>
      <el-form label-width="90px" label-position="left">
        <el-form-item label="训练儿童">
          <el-select v-model="selectedChildId" placeholder="请选择儿童" style="width: 100%"
                     @change="onChildChange">
            <el-option v-for="c in children" :key="c.id" :label="c.nickname" :value="c.id" />
          </el-select>
          <div class="field-hint">选择会保存在本机，训练请求会明确带上这位儿童。</div>
        </el-form-item>
        <el-form-item label="训练任务">
          <el-select v-model="taskId" placeholder="请选择训练任务" filterable style="width: 100%">
            <el-option-group label="动作类（举手、拍手等）">
              <el-option v-for="t in actionTasks" :key="t.task_id" :label="t.name" :value="t.task_id" />
            </el-option-group>
            <el-option-group label="生活技能类（多步骤）">
              <el-option v-for="t in skillTasks" :key="t.task_id" :label="t.name" :value="t.task_id" />
            </el-option-group>
          </el-select>
        </el-form-item>
        <el-form-item label="家庭场景">
          <el-select v-model="sceneId" placeholder="请选择场景" style="width: 100%">
            <el-option v-for="s in scenes" :key="s.id" :label="s.name" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="所需提示">
          <el-tag type="primary" effect="light">语音提示</el-tag>
          <div class="voice-preview">
            <b>实际播报内容：</b>
            开始「我们开始啦，来做这个动作吧」；下一轮「第几个动作，第几轮，准备好咯」；鼓励「做得好，真棒！」；结束「今天的训练结束啦，真棒！」
            <span>家长录音优先，音色可在「档案与设置」调整。</span>
          </div>
        </el-form-item>
        <el-form-item label="语音播报">
          <el-switch v-model="voiceEnabled" active-text="开" inactive-text="关" />
          <span class="field-hint">默认开启；关闭后只记录语音提示等级，不播放声音。</span>
        </el-form-item>
        <el-form-item label="识别灵敏度">
          <el-select v-model="sensitivity" style="width: 100%">
            <el-option label="宽松（更容易识别）" value="relaxed" />
            <el-option label="标准（默认）" value="standard" />
            <el-option label="严格（减少误判）" value="strict" />
          </el-select>
          <div class="field-hint">孩子动作幅度小建议选宽松；识别过宽误判多时选严格。</div>
        </el-form-item>
        <el-form-item v-if="selectedTask && selectedTask.type === 'skill'" label="自定义物品候选">
          <div class="cont-tags">
            <el-tag v-for="c in containerCandidates" :key="c" size="small"
                    :type="isCustomModel(c) ? 'success' : 'info'">
              {{ c }}{{ isCustomModel(c) ? ' · 家庭自定义' : '' }}
            </el-tag>
            <el-button link type="primary" size="small" @click="refreshCustomModels(true)">
              刷新家庭模型
            </el-button>
          </div>
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="autoScreen" size="small" style="margin-right: 14px">自动弹出大屏</el-checkbox>
          <el-button size="small" @click="openScreen">手动打开大屏</el-button>
          <el-button type="primary" @click="start" :disabled="state === 'running'">开始训练</el-button>
          <el-button @click="pause" :disabled="state !== 'running'">暂停</el-button>
          <el-button @click="resume" :disabled="state !== 'paused'">恢复</el-button>
          <el-button type="danger" @click="stop" :disabled="state !== 'running' && state !== 'paused'">结束</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>摄像头画面（电脑端采集）</template>
      <div class="video-wrap">
        <img v-if="cameraRunning && !cameraStreamError" :src="streamUrl" alt="摄像头画面"
             class="video" @error="onCameraImageError" />
        <div v-else class="video placeholder">
          {{ cameraStreamError ? '摄像头画面暂不可用，请检查连接后刷新' : '摄像头未启动' }}
        </div>
      </div>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>实时识别状态</template>
      <template v-if="status && state !== 'idle'">
        <p>训练状态：<el-tag :type="stateType">{{ stateText }}</el-tag></p>
        <p v-if="status.plan_mode" class="plan-progress">
          方案进度：第 {{ (status.plan_index || 0) + 1 }}/{{ (status.plan_tasks || []).length }} 个动作
          · {{ status.plan_results ? status.plan_results.length : 0 }}/{{ status.plan_total }} 轮
          <el-progress :percentage="planPercent" :stroke-width="6" class="plan-bar" />
        </p>

        <!-- 动作类任务 -->
        <template v-if="status.task_type !== 'skill'">
          <p v-if="status.target_action">目标动作：{{ status.target_action }}</p>
          <p>当前识别：{{ status.current_action || '无' }}
            <el-tag v-if="status.detected_now" type="success" size="small">已命中</el-tag>
          </p>
        </template>

        <!-- 生活技能类（多步骤）任务 -->
        <template v-else>
          <p v-if="status.target_object">目标物品：{{ status.target_object }}</p>
          <p v-if="status.containers" class="cont-line">
            自定义物品候选：
            <el-tag v-for="c in status.containers" :key="c" size="small"
                    :type="isCustomModel(c) ? 'success' : 'info'">
              {{ c }}{{ isCustomModel(c) ? ' · 家庭自定义' : '' }}
            </el-tag>
          </p>
          <p>当前步骤：<b>{{ stepName(status.current_step) }}</b></p>
          <p>交互状态：{{ status.current_interaction }}</p>
          <div class="steps">
            <span v-for="(s, i) in stepList" :key="s" class="step-chip"
                  :class="{ done: (status.completed_steps || []).includes(s), current: status.current_step === s }">
              {{ i + 1 }}. {{ stepName(s) }}
            </span>
          </div>
        </template>

        <p>{{ status.message }}</p>
      </template>
      <template v-else>尚未开始训练</template>
    </el-card>

  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import api, {
  getSavedChildId, normalizeChildId, saveSelectedChildId, resolveSelectedChildId,
} from '../api'
import { createVisibilityPoll } from '../poll'

const tasks = ref([])
const scenes = ref([])
const plan = ref([])
const children = ref([])
const selectedChildId = ref(null)
const cameraStreamError = ref(false)
let disposed = false
const taskId = ref('')
const sceneId = ref('')
const promptLevel = ref(2)            // 固定为语音提示，兼容历史报告等级
const voiceEnabled = ref(true)        // 默认真实播报，家长可临时关闭
const sensitivity = ref('standard')  // relaxed / standard / strict
const autoScreen = ref(true)
const status = ref(null)
const customModels = ref([])

const KIND_TEXT = { strengthen: '需加强', consolidate: '巩固', new: '新动作', review: '复习' }
const KIND_TYPE = { strengthen: 'danger', consolidate: 'warning', new: 'primary', review: 'info' }
function kindText(k) { return KIND_TEXT[k] || k }
function kindType(k) { return KIND_TYPE[k] || 'info' }
const streamUrl = '/api/camera/stream'

const STEP_MAP = {
  find_toy: '寻找玩具', approach_toy: '接近玩具', pick_toy: '拿起玩具',
  move_toy: '移动玩具', place_toy: '放入收纳盒',
}
const stepList = ['find_toy', 'approach_toy', 'pick_toy', 'move_toy', 'place_toy']

const actionTasks = computed(() => tasks.value.filter(t => t.type === 'action'))
const skillTasks = computed(() => tasks.value.filter(t => t.type === 'skill'))
const planReps = computed(() => plan.value.reduce((n, p) => n + (p.reps || 1), 0))
const planPercent = computed(() => {
  const s = status.value
  if (!s || !s.plan_mode || !s.plan_total) return 0
  return Math.min(100, Math.round((s.plan_results || []).length / s.plan_total * 100))
})
const state = computed(() => status.value ? status.value.state : 'idle')
const cameraRunning = computed(() => status.value && status.value.camera && status.value.camera.running)
watch(cameraRunning, (running) => { if (running) cameraStreamError.value = false })
const selectedTask = computed(() => tasks.value.find(t => t.task_id === taskId.value))
const containerCandidates = computed(() => {
  const t = selectedTask.value
  if (!t || t.type !== 'skill') return []
  const base = (t.params && t.params.containers) || []
  const merged = [...base]
  customModels.value.forEach(c => { if (!merged.includes(c)) merged.push(c) })
  return merged
})
function isCustomModel(name) { return customModels.value.includes(name) }

async function refreshCustomModels(notify = false) {
  try {
    const c = await api.calibrationModels()
    if (!disposed) customModels.value = (c.data.models || []).map(m => m.class_name)
    if (notify && !disposed) ElMessage.success('家庭模型已刷新')
  } catch {
    if (notify && !disposed) ElMessage.warning('刷新家庭模型失败，请检查后端是否已启动')
  }
}

const stateMap = { idle: '空闲', running: '训练中', paused: '已暂停', done: '已完成', aborted: '已结束' }
const stateText = computed(() => stateMap[state.value] || state.value)
const stateType = computed(() =>
  ({ running: 'primary', paused: 'warning', done: 'success', aborted: 'info', idle: 'info' }[state.value] || 'info'))

function stepName(key) { return STEP_MAP[key] || key || '—' }

function onChildChange(id) {
  selectedChildId.value = saveSelectedChildId(id)
}

function onCameraImageError() {
  cameraStreamError.value = true
}

function requireChild() {
  if (selectedChildId.value != null) return true
  if (!disposed) ElMessage.warning('请先选择儿童档案')
  return false
}

async function loadBase() {
  try {
    const [t, s, p, c] = await Promise.all([
      api.tasks(), api.scenes(), api.plan(), api.children(),
    ])
    tasks.value = t.data.tasks || []
    scenes.value = s.data.scenes || []
    plan.value = p.data.plan || []
    children.value = c.data.children || []
    selectedChildId.value = resolveSelectedChildId(
      children.value, getSavedChildId(), null)
    saveSelectedChildId(selectedChildId.value)
    if (scenes.value.length) sceneId.value = scenes.value[0].id
    // 默认选中推荐方案第一个动作（免手动选任务）
    if (plan.value.length && !taskId.value) taskId.value = plan.value[0].task_id
    // 若从「报告」栏目按建议跳转过来，采用报告中推荐的动作序列
    try {
      const raw = sessionStorage.getItem('plan_task_ids')
      if (raw) {
        const ids = JSON.parse(raw)
        if (Array.isArray(ids) && ids.length) {
          plan.value = ids.map(id => plan.value.find(p => p.task_id === id)).filter(Boolean)
          if (!plan.value.length) plan.value = ids.map(id => ({
            task_id: id, name: id, kind: 'review', reason: '来自专业报告推荐',
          }))
          taskId.value = plan.value[0].task_id
          if (!disposed) ElMessage.success('已采用报告中的训练建议')
        }
        sessionStorage.removeItem('plan_task_ids')
      }
    } catch {
      // 会话里残留的推荐数据不可用时忽略即可
    }
  } catch {
    if (!disposed) ElMessage.error('训练基础数据加载失败，请稍后重试')
  }
  // 家庭自定义模型列表（训练完成后自动作为放置目标候选）
  if (!disposed) await refreshCustomModels()
}

async function refreshStatus() {
  if (disposed) return
  try {
    const r = await api.trainingStatus()
    if (disposed) return
    const prev = status.value ? status.value.state : null
    const data = r.data || {}
    status.value = data
    // 校准完成后训练状态会带回最新模型列表，无需重新进入页面
    if (Array.isArray(data.custom_models)) customModels.value = data.custom_models
    // 后端状态若带回 child_id，优先采用（多儿童切换时以实际训练会话为准）
    if (data.child_id != null && children.value.length) {
      const sid = normalizeChildId(data.child_id)
      if (children.value.some(c => normalizeChildId(c.id) === sid)) {
        selectedChildId.value = sid
        saveSelectedChildId(sid)
      }
    }
    const cur = data.state
    // 训练结束（running/paused -> done/aborted）时提示到「报告」栏目查看专业报告
    if ((prev === 'running' || prev === 'paused') &&
        (cur === 'done' || cur === 'aborted') && data.session_id) {
      ElMessage({
        type: 'success',
        message: '训练结束，请到「报告」栏目查看本次专业分析报告',
        duration: 6000,
      })
    }
  } catch {
    // 轮询失败静默处理，避免频繁打扰家长
  }
}

function openScreen() {
  if (disposed) return
  // 必须在用户点击的同步上下文里 window.open，否则会被浏览器弹窗拦截
  const url = window.location.href.split('#')[0] + '#/training-screen'
  const w = window.open(url, 'starcompanion_train_screen',
    'width=1280,height=860,menubar=no,toolbar=no,location=no,status=no')
  if (w) {
    w.focus()
    return
  }
  ElMessage.warning('浏览器拦截了弹窗，请允许本站弹出窗口后重试')
}

async function prepareCameraAndScreen() {
  try { await api.startCamera() } catch {
    if (!disposed) ElMessage.warning('摄像头启动失败，请检查设备连接')
  }
  if (autoScreen.value) openScreen()
}

function pickPlan(p) {
  taskId.value = p.task_id
  ElMessage.success(`已选择「${p.name}」，可点「开始这项」单独训练，或点上方按推荐开始全部`)
}

async function startOne(p) {
  if (!requireChild()) return
  taskId.value = p.task_id
  try {
    await prepareCameraAndScreen()
    const r = await api.startTraining({
      task_id: p.task_id, child_id: selectedChildId.value,
      scene_id: sceneId.value || null,
      prompt_level: promptLevel.value, hold_sec: 2.0,
      voice_enabled: voiceEnabled.value, sensitivity: sensitivity.value,
    })
    if (disposed) return
    ElMessage({ type: r.data.ok ? 'success' : 'warning', message: r.data.msg || '已开始训练' })
    await refreshStatus()
  } catch (e) {
    if (!disposed) {
      ElMessage.error('开始训练失败：' + (e.response?.data?.detail || '请检查后端与摄像头'))
    }
  }
}

async function startRecommended() {
  if (!plan.value.length) return
  if (!requireChild()) return
  // 先异步拉起摄像头（大屏打开即刻有画面），再弹大屏，最后启动训练
  try {
    await prepareCameraAndScreen()
    const task_ids = plan.value.map(p => p.task_id).filter(Boolean)
    const reps = plan.value.map(p => p.reps || 1)
    const r = await api.startPlan({
      child_id: selectedChildId.value,
      scene_id: sceneId.value || null,
      prompt_level: promptLevel.value,
      voice_enabled: voiceEnabled.value, sensitivity: sensitivity.value,
      hold_sec: 2.0,
      task_ids,
      reps,
    })
    if (disposed) return
    ElMessage({
      type: r.data.ok ? 'success' : 'warning',
      message: r.data.msg || '已按今日推荐开始训练',
    })
    await refreshStatus()
  } catch (e) {
    if (!disposed) {
      ElMessage.error('启动推荐训练失败：' + (e.response?.data?.detail || '请检查后端与摄像头'))
    }
  }
}

async function start() {
  if (!taskId.value) { ElMessage.warning('请先选择训练任务'); return }
  if (!requireChild()) return
  try {
    await prepareCameraAndScreen()
    const r = await api.startTraining({
      task_id: taskId.value, child_id: selectedChildId.value,
      scene_id: sceneId.value || null,
      prompt_level: promptLevel.value, voice_enabled: voiceEnabled.value,
      sensitivity: sensitivity.value, hold_sec: 2.0,
    })
    if (disposed) return
    ElMessage({ type: r.data.ok ? 'success' : 'warning', message: r.data.msg })
    await refreshStatus()
  } catch (e) {
    if (!disposed) {
      ElMessage.error('开始训练失败：' + (e.response?.data?.detail || '请检查后端与摄像头'))
    }
  }
}
async function pause() {
  try {
    const r = await api.pauseTraining(); ElMessage.success(r.data.msg || '已暂停训练')
  } catch (e) { ElMessage.error('暂停失败，请检查后端连接') }
  refreshStatus()
}
async function resume() {
  try {
    const r = await api.resumeTraining(); ElMessage.success(r.data.msg || '已继续训练')
  } catch (e) { ElMessage.error('恢复失败，请检查后端连接') }
  refreshStatus()
}
async function stop() {
  try {
    const r = await api.stopTraining(); ElMessage.success(r.data.msg || '训练已结束，报告已生成')
  } catch (e) { ElMessage.error('结束训练失败，请检查后端连接') }
  refreshStatus()
}

let poll = null
onMounted(async () => {
  await loadBase()
  if (disposed) return
  await refreshStatus()
  if (disposed) return
  poll = createVisibilityPoll(refreshStatus, 2000)
  poll.start()
})
onUnmounted(() => {
  disposed = true
  if (poll) poll.stop()
})
</script>

<style scoped>
.plan-list { display: flex; flex-direction: column; gap: 10px; }
.plan-item {
  display: flex; align-items: flex-start; gap: 12px; padding: 12px 14px;
  border-radius: 12px; background: #f7f8fc; cursor: pointer;
  transition: all 0.15s ease; border: 1px solid transparent;
}
.plan-item:hover { border-color: #d6defc; background: #f2f5ff; }
.plan-no {
  width: 24px; height: 24px; border-radius: 50%;
  background: #f2f5fa; color: #7c8ca6;
  border: 1px solid #e2e9f4;
  display: flex; align-items: center; justify-content: center;
  font-weight: 600; font-size: 12px; flex-shrink: 0;
  transition: all 0.18s ease;
}
.plan-no.picked {
  background: #eaf2fd; color: var(--primary);
  border-color: rgba(11, 99, 206, 0.32);
}
.plan-info { flex: 1; }
.plan-go { flex-shrink: 0; align-self: center; }
.field-hint { color: #8a91a6; font-size: 12px; line-height: 1.5; margin-top: 4px; }
.voice-preview {
  margin-top: 6px; padding: 8px 10px; border-radius: 8px;
  background: #f6f9fd; color: #5a6a80; font-size: 12px; line-height: 1.7;
}
.voice-preview b { color: #0b63ce; }
.voice-preview span { display: block; color: #8a91a6; }
.plan-name { font-size: 15px; font-weight: 600; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.plan-rate { color: #8a91a6; font-size: 12px; font-weight: 400; }
.plan-reps { margin-left: 4px; }
.plan-progress { color: #4b5568; font-size: 13px; }
.plan-bar { margin-top: 6px; }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.plan-reason { color: #8a91a6; font-size: 13px; margin-top: 3px; }
.cont-tags { display: flex; flex-wrap: wrap; gap: 8px; }
.cont-line { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 4px 0; }
.video-wrap { display: flex; justify-content: center; }
.video {
  width: 100%; max-width: 640px; border-radius: 14px; background: #000;
  box-shadow: 0 10px 30px rgba(20, 30, 60, 0.18);
}
.placeholder {
  width: 100%; max-width: 640px; height: 360px;
  display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #eef1f8 0%, #e6e9f5 100%);
  color: #a3a9bd; border-radius: 14px; font-size: 15px;
}
.steps { display: flex; flex-wrap: wrap; gap: 10px; margin: 10px 0; }
.step-chip {
  padding: 8px 16px; border-radius: 20px; background: #f1f3f8; color: #9aa1b3;
  font-size: 13px; font-weight: 500; transition: all 0.2s ease;
}
.step-chip.done { background: linear-gradient(135deg, #e7f7e4, #d3f0cf); color: #3e9b3e; }
.step-chip.current {
  background: var(--primary-grad); color: #fff; font-weight: 600;
  box-shadow: 0 4px 12px rgba(11, 99, 206, 0.28);
}
.report-head { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; }
.report-task { font-size: 17px; font-weight: 600; color: #1f2430; }
.report-desc { margin-bottom: 6px; }
.report-block { margin-top: 14px; }
.report-subtitle { font-size: 14px; font-weight: 600; color: #344054; margin-bottom: 6px; }
.report-text { color: #5b6480; line-height: 1.7; font-size: 14px; margin: 0; }
</style>
