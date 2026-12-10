export function createVisibilityPoll(task, intervalMs) {
  let timer = null
  let listening = false

  function startTimer() {
    if (timer || document.hidden) return
    timer = setInterval(task, intervalMs)
  }

  function stopTimer() {
    if (timer) clearInterval(timer)
    timer = null
  }

  function onVisibilityChange() {
    if (document.hidden) {
      stopTimer()
      return
    }
    task()
    startTimer()
  }

  return {
    start() {
      if (listening) return
      listening = true
      document.addEventListener('visibilitychange', onVisibilityChange)
      startTimer()
    },
    stop() {
      listening = false
      document.removeEventListener('visibilitychange', onVisibilityChange)
      stopTimer()
    },
  }
}
