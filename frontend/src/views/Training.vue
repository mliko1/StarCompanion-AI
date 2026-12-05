<template>
  <div>
    <h2 class="page-title">训练操作</h2>

    <el-card shadow="never" class="block">
      <template #header>今日推荐训练计划（根据历史完成情况自动生成）</template>
      <div v-if="plan.length" class="plan-list">
        <div v-for="(p, i) in plan" :key="p.task_id" class="plan-item" @click="taskId = p.task_id">
          <span class="plan-no" :class="{ picked: taskId === p.task_id }">{{ i + 1 }}</span>
          <div class="plan-info">
            <div class="plan-name">
              {{ p.name }}
              <el-tag size="small" :type="kindType(p.kind)" effect="light">{{ kindText(p.kind) }}</el-tag>
              <span class="plan-rate">完成率 {{ (p.rate * 100).toFixed(0) }}%</span>
            </div>
            <div class="plan-reason">{{ p.reason }}</div>
          </div>
        </div>
      </div>
      <div v-else class="muted">暂无训练记录，点击下方「开始训练」即可开始第一次训练</div>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>选择训练任务</template>
      <el-form label-width="90px" label-position="left">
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
        <el-form-item label="提示等级">
          <el-select v-model="promptLevel" style="width: 100%">
            <el-option v-for="(label, i) in promptLabels" :key="i" :label="label" :value="i" />
          </el-select>
        </el-form-item>
        <el-form-item>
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
        <img v-if="cameraRunning" :src="streamUrl" alt="摄像头画面" class="video" />
        <div v-else class="video placeholder">摄像头未启动</div>
      </div>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>实时识别状态</template>
      <template v-if="status && state !== 'idle'">
        <p>训练状态：<el-tag :type="stateType">{{ stateText }}</el-tag></p>

        <!-- 提示功能：当前等级 + 实时提示语 + 家长手动调整 -->
        <div v-if="state === 'running' || state === 'paused'"
             class="prompt-box" :class="'lv' + (status.prompt_level || 0)">
          <div class="prompt-head">
            <span class="prompt-title">
              当前提示：{{ status.prompt_label || promptLabels[status.prompt_level || 0] }}
            </span>
            <span class="prompt-count">已提示 {{ status.prompt_count || 0 }} 次</span>
          </div>
          <div class="prompt-text">{{ status.prompt_message || '等待训练开始' }}</div>
          <div class="prompt-actions">
            <el-button v-for="(label, i) in promptLabels" :key="i" size="small" round
                       :type="(status.prompt_level || 0) === i ? 'primary' : ''"
                       @click="changePrompt(i)">{{ label }}</el-button>
          </div>
        </div>

        <!-- 动作类任务 -->
        <template v-if="status.task_type !== 'skill'">
          <p v-if="status.target_action">目标动作：{{ status.target_action }}</p>
          <p>当前识别：{{ status.current_action || '无' }}
            <el-tag v-if="status.detected_now" type="success" size="small">已命中</el-tag>
          </p>
          <p v-if="isInstantTarget">
            识别进度：<b>{{ status.instant_count || 0 }} / {{ status.instant_required || 3 }}</b> 次
          </p>
        </template>

        <!-- 生活技能类（多步骤）任务 -->
        <template v-else>
          <p v-if="status.target_object">目标物品：{{ status.target_object }}</p>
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
import { ref, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

const tasks = ref([])
const scenes = ref([])
const plan = ref([])
const taskId = ref('')
const sceneId = ref('')
const promptLevel = ref(0)
const status = ref(null)

const KIND_TEXT = { strengthen: '需加强', consolidate: '巩固', new: '新动作', review: '复习' }
const KIND_TYPE = { strengthen: 'danger', consolidate: 'warning', new: 'primary', review: 'info' }
function kindText(k) { return KIND_TEXT[k] || k }
function kindType(k) { return KIND_TYPE[k] || 'info' }
const promptLabels = ['独立完成', '视觉提示', '语音提示', '动作示范', '家长协助']
const INSTANT_ACTIONS = ['clap', 'clap_overhead', 'wave_left', 'wave_right', 'wave_both']
const streamUrl = '/api/camera/stream'

const STEP_MAP = {
  find_toy: '寻找玩具', approach_toy: '接近玩具', pick_toy: '拿起玩具',
  move_toy: '移动玩具', place_toy: '放入收纳盒',
}
const stepList = ['find_toy', 'approach_toy', 'pick_toy', 'move_toy', 'place_toy']

const actionTasks = computed(() => tasks.value.filter(t => t.type === 'action'))
const skillTasks = computed(() => tasks.value.filter(t => t.type === 'skill'))
const state = computed(() => status.value ? status.value.state : 'idle')
const cameraRunning = computed(() => status.value && status.value.camera && status.value.camera.running)
const isInstantTarget = computed(() =>
  !!(status.value && INSTANT_ACTIONS.includes(status.value.target_action)))

const stateMap = { idle: '空闲', running: '训练中', paused: '已暂停', done: '已完成', aborted: '已结束' }
const stateText = computed(() => stateMap[state.value] || state.value)
const stateType = computed(() =>
  ({ running: 'primary', paused: 'warning', done: 'success', aborted: 'info', idle: 'info' }[state.value] || 'info'))

function stepName(key) { return STEP_MAP[key] || key || '—' }

async function loadBase() {
  const [t, s, p] = await Promise.all([api.tasks(), api.scenes(), api.plan()])
  tasks.value = t.data.tasks
  scenes.value = s.data.scenes
  plan.value = p.data.plan || []
  if (scenes.value.length) sceneId.value = scenes.value[0].id
  // 默认选中推荐方案第一个动作（免手动选任务）
  if (plan.value.length && !taskId.value) taskId.value = plan.value[0].task_id
}
async function refreshStatus() {
  try {
    const r = await api.trainingStatus()
    status.value = r.data
  } catch (e) { console.warn(e) }
}

async function start() {
  if (!taskId.value) { ElMessage.warning('请先选择训练任务'); return }
  const r = await api.startTraining({
    task_id: taskId.value, scene_id: sceneId.value || null,
    prompt_level: promptLevel.value, hold_sec: 2.0,
  })
  ElMessage({ type: r.data.ok ? 'success' : 'warning', message: r.data.msg })
  refreshStatus()
}
async function pause() { await api.pauseTraining(); refreshStatus() }
async function resume() { await api.resumeTraining(); refreshStatus() }
async function stop() { await api.stopTraining(); refreshStatus() }

async function changePrompt(level) {
  const r = await api.setPrompt({ level })
  if (!r.data.ok) ElMessage.warning(r.data.msg || '调整失败')
  else ElMessage.success(r.data.message || '提示等级已更新')
  refreshStatus()
}

onMounted(async () => {
  await loadBase()
  await refreshStatus()
})
setInterval(refreshStatus, 2000)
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
.plan-name { font-size: 15px; font-weight: 600; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.plan-rate { color: #8a91a6; font-size: 12px; font-weight: 400; }
.plan-reason { color: #8a91a6; font-size: 13px; margin-top: 3px; }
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
.prompt-box {
  margin: 12px 0 14px; padding: 14px 16px; border-radius: 12px;
  background: #fffaf0; border: 1px solid #f4e3b8;
}
.prompt-box.lv0 { background: #f6f9fd; border-color: #e2eaf5; }
.prompt-head {
  display: flex; justify-content: space-between; align-items: center;
  margin-bottom: 6px;
}
.prompt-title { font-weight: 600; font-size: 14px; color: #8a6d1f; }
.prompt-box.lv0 .prompt-title { color: #4a5a72; }
.prompt-count { font-size: 12px; color: #a89a74; }
.prompt-text { font-size: 14px; line-height: 1.6; color: #6b5a2c; }
.prompt-box.lv0 .prompt-text { color: #475467; }
.prompt-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.prompt-actions .el-button { margin-left: 0; }
</style>
