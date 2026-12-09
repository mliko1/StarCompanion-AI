<template>
  <div>
    <h2 class="page-title">档案与系统设置</h2>

    <el-card shadow="never" class="block">
      <template #header>账号</template>
      <div class="account">
        <span class="muted">当前账号：{{ account || '—' }}</span>
        <div class="account-actions">
          <el-button size="small" round @click="passwordDialog = true">修改密码</el-button>
          <el-button size="small" round @click="onLogout">退出登录</el-button>
        </div>
      </div>
    </el-card>

    <el-dialog v-model="passwordDialog" title="修改密码" width="min(420px, 92vw)" :close-on-click-modal="false">
      <el-form label-width="90px">
        <el-form-item label="原密码" required>
          <el-input v-model="pwdForm.old" type="password" show-password autocomplete="current-password" placeholder="请输入当前密码" />
        </el-form-item>
        <el-form-item label="新密码" required>
          <el-input v-model="pwdForm.new" type="password" show-password autocomplete="new-password" placeholder="至少 6 位" />
        </el-form-item>
        <el-form-item label="确认新密码" required>
          <el-input v-model="pwdForm.confirm" type="password" show-password autocomplete="new-password" placeholder="再次输入新密码" @keyup.enter="onChangePassword" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="closePasswordDialog">取消</el-button>
        <el-button type="primary" :loading="pwdSaving" @click="onChangePassword">确认修改</el-button>
      </template>
    </el-dialog>

    <el-card shadow="never" class="block">
      <template #header>
        <div class="card-head">
          <span>儿童档案</span>
          <el-button type="primary" size="small" round @click="openAdd">新增儿童</el-button>
        </div>
      </template>
      <div class="table-scroll-hint">↔ 左右滑动查看完整表格</div>
      <el-table :data="children" size="small">
        <el-table-column prop="id" label="#" width="50" />
        <el-table-column prop="nickname" label="昵称" />
        <el-table-column prop="birth_year" label="出生年份" width="90" />
        <el-table-column prop="gender" label="性别" width="70" />
        <el-table-column prop="notes" label="备注" show-overflow-tooltip />
        <el-table-column label="操作" width="130">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button size="small" link type="danger" @click="removeChild(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!children.length" class="muted">暂无档案，点击右上角「新增儿童」添加</div>
    </el-card>

    <el-dialog v-model="dialogVisible" :title="editingId ? '编辑儿童档案' : '新增儿童档案'" width="min(420px, 92vw)">
      <el-form label-width="80px">
        <el-form-item label="昵称" required>
          <el-input v-model="form.nickname" placeholder="如 小明" />
        </el-form-item>
        <el-form-item label="出生年份">
          <el-input-number v-model="form.birth_year" :min="2000" :max="2030" :controls="false" style="width: 100%" />
        </el-form-item>
        <el-form-item label="性别">
          <el-select v-model="form.gender" placeholder="请选择" style="width: 100%">
            <el-option label="男" value="男" />
            <el-option label="女" value="女" />
            <el-option label="其他" value="其他" />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.notes" type="textarea" :rows="3" placeholder="如：喜欢积木、对声音敏感等" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="childSaving" @click="saveChild">保存</el-button>
      </template>
    </el-dialog>

    <el-card shadow="never" class="block">
      <template #header>训练任务列表（{{ tasks.length }} 项）</template>
      <div class="table-scroll-hint">↔ 左右滑动查看完整表格</div>
      <el-table :data="tasks" size="small" max-height="360">
        <el-table-column prop="name" label="任务名称" />
        <el-table-column label="类型" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.type === 'action' ? '' : 'warning'">
              {{ row.type === 'action' ? '动作' : '生活技能' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="category" label="分类" width="110" />
        <el-table-column prop="difficulty" label="难度" width="70" />
      </el-table>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>
        <div class="card-head">
          <span>个性化语音（音色 / 家长录音）</span>
          <el-button size="small" type="primary" round :loading="voiceSaving" @click="saveVoice">保存音色</el-button>
        </div>
      </template>
      <div class="voice-grid">
        <div class="voice-field">
          <span class="voice-label">AI 音色</span>
          <el-select v-model="voiceForm.voice" filterable allow-create style="width: 280px">
            <el-option v-for="v in voices" :key="v" :label="v" :value="v" />
          </el-select>
        </div>
        <div class="voice-field">
          <span class="voice-label">语速 {{ voiceForm.rate }}</span>
          <el-slider v-model="voiceForm.rate" :min="-5" :max="5" style="width: 180px" />
        </div>
        <div class="voice-field">
          <span class="voice-label">音量 {{ voiceForm.volume }}</span>
          <el-slider v-model="voiceForm.volume" :min="0" :max="100" style="width: 180px" />
        </div>
      </div>
      <div class="table-scroll-hint">↔ 左右滑动查看完整表格</div>
      <el-table :data="voiceRows" size="small">
        <el-table-column prop="label" label="提示场景" width="120" />
        <el-table-column prop="sample" label="默认播报内容" />
        <el-table-column label="家长录音" width="220">
          <template #default="{ row }">
            <audio v-if="recordings[row.key]" :src="recordings[row.key]" controls
                   style="width: 180px; vertical-align: middle" />
            <span v-else class="muted">未录制</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190">
          <template #default="{ row }">
            <el-button size="small" type="primary" :loading="recording === row.key"
                       @click="recording === row.key ? stopRecord() : startRecord(row.key)">
              {{ recording === row.key ? '停止并保存' : '录制' }}
            </el-button>
            <el-button size="small" link type="danger" :disabled="!recordings[row.key]"
                       @click="removeRecord(row.key)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="voice-tip">
        训练时优先播放家长录音，没有录音的场景使用上面选好的 AI 音色。
        录音保存在本机 <code>data/voice/</code>，只有家长本人能听到，不会上传。
        是否需要播报仍在「训练操作」页由「语音播报」开关决定。
      </div>
    </el-card>

    <el-card shadow="never" class="block">
      <template #header>使用说明</template>
      <ul class="tips">
        <li>电脑运行后端后，手机/平板在同一 Wi-Fi 下，用浏览器打开「电脑局域网 IP:8000」访问。</li>
        <li>电脑局域网 IP 可在命令行输入 <code>ipconfig</code> 查看「IPv4 地址」。</li>
        <li>数据保存在本机 <code>data/xingban.db</code>，多设备共享同一份数据。</li>
        <li>AI 识别结果仅作辅助参考，不能替代专业康复人员判断。</li>
      </ul>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'
import { currentUser, logout, changePassword } from '../auth'

const router = useRouter()
const children = ref([])
const tasks = ref([])
const account = currentUser()

const passwordDialog = ref(false)
const pwdSaving = ref(false)
const pwdForm = ref({ old: '', new: '', confirm: '' })

function closePasswordDialog() {
  passwordDialog.value = false
  pwdForm.value = { old: '', new: '', confirm: '' }
}

async function onChangePassword() {
  const { old, new: next, confirm } = pwdForm.value
  if (!old) { ElMessage.warning('请输入原密码'); return }
  if (!next || next.length < 6) { ElMessage.warning('新密码至少 6 位'); return }
  if (next !== confirm) { ElMessage.warning('两次输入的新密码不一致'); return }
  pwdSaving.value = true
  try {
    const r = await changePassword(old, next)
    if (r.ok) {
      closePasswordDialog()
      ElMessage.success(r.msg || '密码已修改，请重新登录')
      router.replace('/login')
    } else {
      ElMessage.warning(r.msg || '修改失败')
    }
  } finally {
    pwdSaving.value = false
  }
}

const dialogVisible = ref(false)
const childSaving = ref(false)
const editingId = ref(null)
const form = ref({ nickname: '', birth_year: null, gender: '', notes: '' })

function onLogout() {
  logout()
  router.replace('/login')
}

function resetForm() {
  form.value = { nickname: '', birth_year: null, gender: '', notes: '' }
}

function openAdd() {
  editingId.value = null
  resetForm()
  dialogVisible.value = true
}

function openEdit(row) {
  editingId.value = row.id
  form.value = {
    nickname: row.nickname,
    birth_year: row.birth_year,
    gender: row.gender || '',
    notes: row.notes || '',
  }
  dialogVisible.value = true
}

async function saveChild() {
  const name = (form.value.nickname || '').trim()
  if (!name) { ElMessage.warning('请填写昵称'); return }
  if (childSaving.value) return
  const payload = { ...form.value, nickname: name }
  childSaving.value = true
  try {
    const r = editingId.value
      ? await api.updateChild(editingId.value, payload)
      : await api.createChild(payload)
    if (!r.data || !r.data.ok) {
      ElMessage.warning((r.data && r.data.msg) || '保存失败')
      return
    }
    ElMessage.success(editingId.value ? '已更新' : '已添加')
    dialogVisible.value = false
    await loadChildren()
  } catch (e) {
    const detail = e.response && e.response.data && e.response.data.detail
    ElMessage.warning(detail || '保存失败')
  } finally {
    childSaving.value = false
  }
}

async function removeChild(row) {
  try {
    await ElMessageBox.confirm(`确定删除「${row.nickname}」的档案吗？`, '提示', { type: 'warning' })
  } catch { return }
  try {
    const r = await api.deleteChild(row.id)
    ElMessage({ type: r.data.ok ? 'success' : 'warning', message: r.data.msg })
    await loadChildren()
  } catch (e) {
    ElMessage.error('删除失败，请检查后端连接或该档案是否已有训练记录')
  }
}

async function loadChildren() {
  const c = await api.children()
  children.value = c.data.children
}

// ---------- 个性化语音 ----------
const voiceForm = ref({ voice: '', rate: -1, volume: 100 })
const voiceSaving = ref(false)
const voices = ref([])
const recordings = ref({})
const recording = ref('')
const voiceRows = [
  { key: 'start', label: '开始训练', sample: '我们开始啦，来做这个动作吧' },
  { key: 'next', label: '下一轮动作', sample: '第几个动作，第几轮，准备好咯' },
  { key: 'praise', label: '表扬鼓励', sample: '做得好，真棒！' },
  { key: 'retry', label: '再来一次', sample: '做得好，我们再来一次' },
  { key: 'uncertain', label: '需要复核', sample: '这次没看清楚，请家长核对一下哦' },
  { key: 'finish', label: '训练结束', sample: '今天的训练结束啦，真棒！' },
]

async function loadVoice() {
  try {
    const [s, v, r] = await Promise.all([
      api.voiceSettings(), api.voiceVoices(), api.voiceRecordings(),
    ])
    voiceForm.value = s.data
    voices.value = v.data.voices
    if (voiceForm.value.voice && !voices.value.includes(voiceForm.value.voice)) {
      voices.value.unshift(voiceForm.value.voice)
    }
    recordings.value = r.data.recordings
  } catch {
    ElMessage.warning('个性化语音设置加载失败，请稍后重试')
  }
}

async function saveVoice() {
  voiceSaving.value = true
  try {
    voiceForm.value = (await api.saveVoiceSettings(voiceForm.value)).data
    ElMessage.success('音色已保存，下次播报生效')
  } catch (e) {
    ElMessage.error('保存音色失败，请检查后端是否已启动')
  } finally {
    voiceSaving.value = false
  }
}

// 直接采集 PCM 并封装 WAV，避免浏览器 MediaRecorder 编码格式不统一
function encodeWav(chunks, sampleRate) {
  const length = chunks.reduce((n, c) => n + c.length, 0)
  const buffer = new ArrayBuffer(44 + length * 2)
  const view = new DataView(buffer)
  const write = (off, s) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i))
  }
  write(0, 'RIFF'); view.setUint32(4, 36 + length * 2, true); write(8, 'WAVE')
  write(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true)
  view.setUint16(22, 1, true); view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true); view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  write(36, 'data'); view.setUint32(40, length * 2, true)
  let off = 44
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i++) {
      const s = Math.max(-1, Math.min(1, chunk[i]))
      view.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7FFF, true)
      off += 2
    }
  }
  return buffer
}

let recCtx = null
let recProc = null
let recSource = null
let recMute = null
let recStream = null
let recChunks = []
let recKey = ''
let recRate = 16000

async function releaseAudioResources() {
  if (recProc) {
    recProc.onaudioprocess = null
    try { recProc.disconnect() } catch { /* 已断开 */ }
  }
  if (recSource) { try { recSource.disconnect() } catch { /* 已断开 */ } }
  if (recMute) { try { recMute.disconnect() } catch { /* 已断开 */ } }
  if (recStream) recStream.getTracks().forEach((t) => t.stop())
  const ctx = recCtx
  recCtx = null
  recProc = null
  recSource = null
  recMute = null
  recStream = null
  recChunks = []
  recording.value = ''
  if (ctx && ctx.state !== 'closed') {
    try { await ctx.close() } catch { /* 关闭失败不影响下一步 */ }
  }
}

async function startRecord(key) {
  if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    ElMessage.warning(
      '当前页面无法录音：请通过电脑本机 localhost 或 HTTPS 打开；局域网 HTTP 下浏览器不开放麦克风。')
    return
  }
  try {
    recStream = await navigator.mediaDevices.getUserMedia({ audio: true })
    recCtx = new (window.AudioContext || window.webkitAudioContext)()
    if (recCtx.state === 'suspended') await recCtx.resume()
    recRate = recCtx.sampleRate
    recChunks = []
    recSource = recCtx.createMediaStreamSource(recStream)
    recProc = recCtx.createScriptProcessor(4096, 1, 1)
    recProc.onaudioprocess = (e) => {
      recChunks.push(new Float32Array(e.inputBuffer.getChannelData(0)))
    }
    // 静音节点只用于让 ScriptProcessor 持续回调，避免麦克风回放造成啸叫
    recMute = recCtx.createGain()
    recMute.gain.value = 0
    recSource.connect(recProc)
    recProc.connect(recMute)
    recMute.connect(recCtx.destination)
    recKey = key
    recording.value = key
  } catch (e) {
    await releaseAudioResources()
    const detail = typeof (e && e.message) === 'string' && e.message
      ? e.message : '请检查浏览器麦克风权限'
    ElMessage.warning('无法使用麦克风：' + detail)
  }
}

async function stopRecord() {
  if (!recCtx) return
  const key = recKey
  const rate = recRate
  const chunks = recChunks
  await releaseAudioResources()
  const samples = chunks.reduce((n, c) => n + c.length, 0)
  if (samples < rate * 0.4) { ElMessage.warning('录音太短，请按住多说几个字'); return }
  try {
    await api.uploadVoiceRecording(key, new Blob([encodeWav(chunks, rate)], { type: 'audio/wav' }))
    ElMessage.success('家长语音已保存，训练时会优先播放')
    await loadVoice()
  } catch (e) {
    const detail = e.response && e.response.data && e.response.data.detail
    ElMessage.error('保存录音失败：' + (typeof detail === 'string' && detail ? detail : '请检查后端'))
  }
}

async function removeRecord(key) {
  try {
    await api.deleteVoiceRecording(key)
    await loadVoice()
    ElMessage.success('已删除该录音')
  } catch (e) {
    ElMessage.error('删除失败')
  }
}

onMounted(async () => {
  try {
    const [c, t] = await Promise.all([api.children(), api.tasks()])
    children.value = c.data.children
    tasks.value = t.data.tasks
  } catch (e) {
    ElMessage.error('档案或任务列表加载失败，请检查后端是否已启动')
  }
  await loadVoice()
})
onUnmounted(() => { releaseAudioResources() })
</script>

<style scoped>
.account { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.account-actions { display: flex; gap: 8px; }
.card-head { display: flex; align-items: center; justify-content: space-between; }
.voice-grid { display: flex; flex-wrap: wrap; align-items: center; gap: 24px; margin-bottom: 12px; }
.voice-field { display: flex; flex-direction: column; gap: 4px; }
.voice-label { color: #6b7391; font-size: 13px; }
.voice-tip { color: #8a91a6; font-size: 12px; line-height: 1.8; margin-top: 10px; }
.voice-tip code {
  background: #eef1f8; padding: 2px 6px; border-radius: 5px; font-size: 12px;
}
.tips { padding-left: 20px; line-height: 2.1; color: #5b6480; }
.tips code {
  background: #eef1f8; padding: 2px 8px; border-radius: 6px;
  color: #0b63ce; font-family: Consolas, monospace; font-size: 13px;
}
</style>
