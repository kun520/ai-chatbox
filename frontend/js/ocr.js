(function () {
    'use strict';

    var DOC_TYPES = { BL: '提单（B/L）', INV: '发票（Invoice）', BC: '名片（Business Card）', OTHER: '其他单据' };
    var IDENTITY_KEY = 'mce_identity';

    var params = new URLSearchParams(window.location.search);
    var docType = (params.get('t') || 'DEFAULT').toUpperCase();
    if (docType !== 'DEFAULT' && !DOC_TYPES[docType]) docType = 'DEFAULT';
    // 由「创建一个 job」打开时带上页面类型：OE/OI/AE/AI
    var jobCode = (params.get('job') || '').toUpperCase();
    if (['OE', 'OI', 'AE', 'AI'].indexOf(jobCode) === -1) jobCode = '';

    var dropZone = document.getElementById('dropZone');
    var fileInput = document.getElementById('fileInput');
    var fileName = document.getElementById('fileName');
    var fileStatus = document.getElementById('fileStatus');
    var textInput = document.getElementById('textInput');
    var resultBox = document.getElementById('result');
    var overlay = document.getElementById('overlay');
    var startBtn = document.getElementById('startBtn');
    var selectedFile = null;

    document.getElementById('docTypeLabel').textContent = 'OCR TYPE：' + (DOC_TYPES[docType] || 'AUTO') + (jobCode ? '  |  ' + jobCode : '');

    // 当前页面所在站点根路径（兼容根站点和子目录部署），再拼出 /api
    function apiBase() {
        var segments = window.location.pathname.split('/');
        segments.pop();
        var base = segments.join('/');
        return (base || '') + '/api';
    }

    function identity() {
        try {
            var raw = sessionStorage.getItem(IDENTITY_KEY);
            return raw ? JSON.parse(raw) : null;
        } catch (ignored) {
            return null;
        }
    }

    function showLoading(show) {
        overlay.hidden = !show;
        startBtn.disabled = show;
    }

    // 结果回传：内嵌在本项目页面里时发给同一来源的父页面；
    // 被业务系统直接弹出时来源未知，沿用原 OCR 页面的通配目标。
    function deliver(payload) {
        if (window.parent && window.parent !== window) {
            window.parent.postMessage(payload, window.location.origin);
        } else if (window.opener) {
            window.opener.postMessage(payload, '*');
        }
    }

    // 纯文本类文件直接在浏览器里读出内容填到文本框；docx/xls/xlsx 用 mammoth、SheetJS 解析；
    // PDF、图片等仍按文件上传识别
    var TEXT_EXTENSIONS = ['txt', 'csv', 'tsv', 'md', 'json', 'log', 'xml', 'html', 'htm'];
    var BINARY_UPLOAD_EXTENSIONS = ['jpg', 'jpeg', 'png', 'bmp', 'webp', 'pdf'];

    function fileExtension(file) {
        var name = (file.name || '').toLowerCase();
        var dot = name.lastIndexOf('.');
        return dot === -1 ? '' : name.slice(dot + 1);
    }

    function readAsText(file) {
        fileStatus.textContent = 'Reading file...';
        var reader = new FileReader();
        reader.onload = function () {
            textInput.value = String(reader.result || '');
            fileStatus.textContent = 'Text file loaded.';
        };
        reader.onerror = function () {
            textInput.value = '';
            fileStatus.textContent = 'Error reading text file.';
        };
        reader.readAsText(file, 'UTF-8');
    }

    function readAsDocx(file) {
        fileStatus.textContent = 'Reading file...';
        var reader = new FileReader();
        reader.onload = function () {
            window.mammoth.extractRawText({ arrayBuffer: reader.result })
                .then(function (result) {
                    textInput.value = result.value || '';
                    fileStatus.textContent = 'DOCX loaded.';
                })
                .catch(function (error) {
                    textInput.value = '';
                    fileStatus.textContent = 'Error reading DOCX: ' + error.message;
                });
        };
        reader.onerror = function () {
            textInput.value = '';
            fileStatus.textContent = 'Error reading file.';
        };
        reader.readAsArrayBuffer(file);
    }

    function readAsSheet(file) {
        fileStatus.textContent = 'Reading file...';
        var reader = new FileReader();
        reader.onload = function () {
            try {
                var workbook = window.XLSX.read(new Uint8Array(reader.result), { type: 'array' });
                var lines = [];
                workbook.SheetNames.forEach(function (sheetName) {
                    var rows = window.XLSX.utils.sheet_to_json(workbook.Sheets[sheetName], { header: 1 });
                    rows.forEach(function (row) {
                        lines.push(row.join('\t'));
                    });
                });
                textInput.value = lines.join('\n');
                fileStatus.textContent = 'Excel loaded.';
            } catch (error) {
                textInput.value = '';
                fileStatus.textContent = 'Error reading Excel: ' + error.message;
            }
        };
        reader.onerror = function () {
            textInput.value = '';
            fileStatus.textContent = 'Error reading file.';
        };
        reader.readAsArrayBuffer(file);
    }

    function setFile(file) {
        selectedFile = file || null;
        if (!selectedFile) {
            fileName.textContent = '';
            fileStatus.textContent = '';
            textInput.value = '';
            return;
        }
        fileName.textContent = selectedFile.name;
        var ext = fileExtension(selectedFile);
        if (TEXT_EXTENSIONS.indexOf(ext) !== -1) {
            readAsText(selectedFile);
        } else if (ext === 'docx' && window.mammoth) {
            readAsDocx(selectedFile);
        } else if ((ext === 'xls' || ext === 'xlsx') && window.XLSX) {
            readAsSheet(selectedFile);
        } else {
            // PDF、图片等二进制文件按文件上传，清空文本框避免混入上一次的文本
            textInput.value = '';
            fileStatus.textContent = BINARY_UPLOAD_EXTENSIONS.indexOf(ext) !== -1
                ? 'Image/PDF selected. Will be sent as file.'
                : 'Unsupported format.';
        }
    }

    async function errorMessage(resp) {
        var payload = null;
        try { payload = await resp.json(); } catch (ignored) { /* 非 JSON 错误体 */ }
        var detail = payload && payload.detail;
        return (detail && detail.error) || (typeof detail === 'string' ? detail : '') || (payload && payload.error) || ('请求失败（' + resp.status + '）');
    }

    async function start() {
        var text = textInput.value.trim();
        if (!text && !selectedFile) {
            resultBox.textContent = '请先选择文件或粘贴文本。';
            return;
        }
        var login = identity();
        if (!login) {
            resultBox.textContent = '缺少登录信息，请从业务系统打开本页面后重试。';
            return;
        }

        var form = new FormData();
        form.append('doc_type', docType);
        if (text) {
            form.append('text', text);
        } else {
            form.append('file', selectedFile);
        }

        showLoading(true);
        resultBox.textContent = 'Recognizing...';
        try {
            var resp = await fetch(apiBase() + '/ocr/recognize', {
                method: 'POST',
                headers: { 'X-Session': login.session },
                body: form
            });
            if (!resp.ok) throw new Error(await errorMessage(resp));
            var payload = await resp.json();
            resultBox.textContent = JSON.stringify(payload.data || {}, null, 2);
            deliver({ type: 'OCR_RESULT', data: payload.data || {} });
        } catch (error) {
            resultBox.textContent = '识别失败：' + error.message;
        } finally {
            showLoading(false);
        }
    }

    function close() {
        deliver({ type: 'OCR_CLOSE' });
        window.close();
    }

    dropZone.addEventListener('click', function () { fileInput.click(); });
    fileInput.addEventListener('change', function () { setFile(this.files[0]); });
    dropZone.addEventListener('dragover', function (event) {
        event.preventDefault();
        dropZone.classList.add('dragover');
    });
    dropZone.addEventListener('dragleave', function (event) {
        event.preventDefault();
        dropZone.classList.remove('dragover');
    });
    dropZone.addEventListener('drop', function (event) {
        event.preventDefault();
        dropZone.classList.remove('dragover');
        if (event.dataTransfer.files.length) setFile(event.dataTransfer.files[0]);
    });

    startBtn.addEventListener('click', start);
    document.getElementById('closeBtn').addEventListener('click', close);
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape') close(); });
})();
