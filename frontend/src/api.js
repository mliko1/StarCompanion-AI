import axios from 'axios'
import { ElMessage } from 'element-plus'

const http = axios.create({ baseURL: '', timeout: 10000, withCredentials: true })

let pending = 0
export function isRequesting() { return pending > 0 }

http.interceptors.request.use((cfg) => { pending += 1; return cfg })

http.interceptors.response.use(
  (r) => { pending = Math.max(0, pending - 1); return r },
  (err) => {
    pending = Math.max(0, pending - 1)
    const status = err.response ? err.response.status : 0
    if (status === 401) {
      if (!window.location.hash.startsWith('#/login')) {
        localStorage.removeItem('xb_user')
        window.location.hash = '#/login'
        ElMessage.warning('登录已失效，请重新登录')
      }
    } else if (status === 403) {
      ElMessage.error('没有权限访问该内容')
    } else if (status >= 500) {
      ElMessage.error('服务暂时不可用，请稍后重试')
    } else if (status === 0 && err.code !== 'ERR_CANCELED') {
      ElMessage.error('无法连接服务，请检查是否已启动训练系统')
    } else if (status >= 400) {
      const detail = err.response && err.response.data && err.response.data.detail
      ElMessage.error(typeof detail === 'string' && detail ? detail : '请求失败，请检查填写内容')
    }
    return Promise.reject(err)
  },
)

export { http }

export default {
  // 基础
  status: () => http.get('/api/status'),
  tasks: () => http.get('/api/tasks'),
  scenes: () => http.get('/api/scenes'),
  children: () => http.get('/api/children'),
  createChild: (payload) => http.post('/api/children', payload),
  updateChild: (id, payload) => http.put(`/api/children/${id}`, payload),
  deleteChild: (id) => http.delete(`/api/children/${id}`),
  plan: () => http.get('/api/plan'),
  // 训练控制
  startTraining: (payload) => http.post('/api/training/start', payload),
  startPlan: (payload) => http.post('/api/training/start-plan', payload),
  pauseTraining: () => http.post('/api/training/pause'),
  resumeTraining: () => http.post('/api/training/resume'),
  stopTraining: () => http.post('/api/training/stop'),
  trainingStatus: () => http.get('/api/training/status'),
  // 摄像头
  cameraStatus: () => http.get('/api/camera/status'),
  startCamera: () => http.post('/api/camera/start'),
  launchDesktop: () => http.post('/api/app/launch-desktop'),
  // 报告
  dashboard: (childId) => http.get('/api/reports/dashboard', { params: { child_id: childId } }),
  sessions: (limit = 20) => http.get('/api/reports/sessions', { params: { limit } }),
  sessionReport: (sessionId) => http.get(`/api/reports/session/${sessionId}`),
  professionalReport: (sessionId) => http.get(`/api/reports/professional/${sessionId}`),
  latestSession: () => http.get('/api/reports/latest_session'),
  reportHistory: (params) => http.get('/api/reports/history', { params }),
  savedReport: (reportId) => http.get(`/api/reports/saved/${reportId}`),
  vision: (pendingOnly = false) =>
    http.get('/api/reports/vision', { params: { pending_only: pendingOnly } }),
  submitReview: (payload) => http.post('/api/reports/review', payload),
  // 个体化适应
  personalProfiles: (childId) =>
    http.get('/api/personalization/profiles', { params: { child_id: childId } }),
  confirmHand: (payload) => http.post('/api/personalization/confirm_hand', payload),
  // 家庭校准（镜头前自动采集 + 自动训练到收敛）
  calibrationModels: () => http.get('/api/calibration/models'),
  calibrationStatus: () => http.get('/api/calibration/status'),
  startCalibration: (payload) => http.post('/api/calibration/collect/start', payload),
  finishCalibration: () => http.post('/api/calibration/finish'),
  stopCalibration: () => http.post('/api/calibration/stop'),
  // 个性化语音（音色 + 家长录音）
  voiceSettings: () => http.get('/api/voice/settings'),
  saveVoiceSettings: (payload) => http.post('/api/voice/settings', payload),
  voiceVoices: () => http.get('/api/voice/voices'),
  voiceRecordings: () => http.get('/api/voice/recordings'),
  uploadVoiceRecording: (key, blob) =>
    http.post(`/api/voice/recordings/${key}`, blob, { headers: { 'Content-Type': 'audio/wav' } }),
  deleteVoiceRecording: (key) => http.delete(`/api/voice/recordings/${key}`),
}
