// 语音识别封装
let recognition = null;
let isRecording = false;
let voiceBtn, voiceIcon, userInput;

window.initVoice = function() {
    voiceBtn = document.getElementById('voiceBtn');
    voiceIcon = document.getElementById('voiceIcon');
    userInput = document.getElementById('userInput');

    if ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window) {
        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        recognition = new SR();
        recognition.lang = 'zh-CN';
        recognition.continuous = false;
        recognition.interimResults = true;

        recognition.onresult = function(e) {
            let transcript = '';
            for (let i = e.resultIndex; i < e.results.length; i++) {
                transcript += e.results[i][0].transcript;
            }
            userInput.value = transcript;
            userInput.dispatchEvent(new Event('input'));
        };

        recognition.onend = function() {
            isRecording = false;
            voiceBtn.classList.remove('recording');
            voiceIcon.textContent = '🎤';
            userInput.placeholder = '输入自然语言查询 …';
        };

        recognition.onerror = function() {
            isRecording = false;
            voiceBtn.classList.remove('recording');
            voiceIcon.textContent = '🎤';
            userInput.placeholder = '输入自然语言查询 …';
        };
    } else {
        console.warn('浏览器不支持语音识别');
    }

    voiceBtn.addEventListener('click', toggleVoice);
};

function toggleVoice() {
    if (!recognition) {
        window.addMessage('⚠️ 您的浏览器不支持语音输入，请使用 Chrome 或 Edge。', 'ai');
        return;
    }

    if (isRecording) {
        recognition.stop();
        isRecording = false;
        voiceBtn.classList.remove('recording');
        voiceIcon.textContent = '🎤';
        userInput.placeholder = '输入自然语言查询 …';
        return;
    }

    try {
        recognition.start();
        isRecording = true;
        voiceBtn.classList.add('recording');
        voiceIcon.textContent = '⏹';
        userInput.placeholder = '🎙️ 正在倾听…';
    } catch (e) {
        console.warn('语音启动失败:', e);
    }
}