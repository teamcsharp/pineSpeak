/* A review-only entry to Pine Box's existing conversation path. */
(function (root) {
  'use strict';
  if (root.PineSpeakConversationDraft) return;
  var dialog, field, notice, reply, send, priorFocus, busy = false, submittedText = null;
  var history = [];
  var conversationId = 'pinespeak-pip-' + (root.crypto && typeof root.crypto.randomUUID === 'function'
    ? root.crypto.randomUUID() : Date.now().toString(36) + '-' + Math.random().toString(36).slice(2));
  function nativeConversation() {
    return root.pineDesktop && typeof root.pineDesktop.post === 'function';
  }
  function node(tag, text) {
    var item = document.createElement(tag);
    if (text) item.textContent = text;
    return item;
  }
  function build() {
    if (dialog) return;
    dialog = node('dialog');
    dialog.id = 'pineSpeakConversationDraft';
    dialog.setAttribute('aria-labelledby', 'pineSpeakConversationTitle');
    dialog.style.cssText = 'width:min(600px,calc(100vw - 36px));max-height:85vh;box-sizing:border-box;background:#10201b;color:#e3f0e8;border:1px solid #557a62;border-radius:12px;padding:20px;font:14px system-ui;z-index:2147483646;-webkit-app-region:no-drag';
    var title = node('h2', 'Pine Box conversation');
    title.id = 'pineSpeakConversationTitle';
    title.style.cssText = 'margin:0 0 10px;font-size:20px';
    var help = node('p', 'Review your words before sending them to Pine. Nothing is sent until you choose Send.');
    field = node('textarea');
    field.setAttribute('aria-label', 'Conversation draft');
    field.maxLength = 100000;
    field.rows = 10;
    field.style.cssText = 'display:block;width:100%;box-sizing:border-box;resize:vertical;min-height:150px;max-height:45vh;background:#09140f;color:inherit;border:1px solid #557a62;padding:12px;border-radius:6px;font:inherit';
    notice = node('p');
    notice.setAttribute('role', 'status');
    reply = node('div');
    reply.hidden = true;
    reply.setAttribute('aria-label', 'Pine response');
    reply.setAttribute('role', 'log');
    reply.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere;max-height:25vh;overflow:auto;border-left:3px solid #7dbe93;padding:8px 12px;margin:12px 0';
    var row = node('div');
    row.style.cssText = 'display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap';
    var close = node('button', 'Keep draft and close');
    close.type = 'button';
    close.onclick = function () { dialog.close(); };
    send = node('button', 'Send to Pine Box');
    send.type = 'button';
    send.onclick = async function () {
      if (busy) return;
      var text = field.value.trim();
      if (!text) { notice.textContent = 'Enter a message first.'; field.focus(); return; }
      var hasTalk = root.PineTalkDot && typeof root.PineTalkDot.act === 'function';
      if (!hasTalk && !nativeConversation()) {
        notice.textContent = 'Pine conversation is unavailable in this window. Open the main Pine Box window or copy the draft.';
        return;
      }
      busy = true;
      send.disabled = true;
      field.disabled = true;
      notice.textContent = 'Handing your message to Pine...';
      try {
        if (hasTalk) {
          await root.PineTalkDot.act(text);
          notice.textContent = 'Handed to Pine. Its voice panel shows the response.';
        } else {
          // The desktop chrome exposes pineDesktop in preload.js. Its
          // agent:post handler authenticates this existing conversation API.
          var messages = history.slice(-20).concat([{role: 'user', content: text}]);
          var result = await root.pineDesktop.post('/v1/chat/completions', {
            messages: messages, conversation_id: conversationId
          });
          var answer = result && result.choices && result.choices[0] &&
            result.choices[0].message && result.choices[0].message.content;
          if (typeof answer !== 'string' || !answer.trim()) {
            throw Error('Pine returned no conversation reply.');
          }
          history = messages.concat([{role: 'assistant', content: answer}]).slice(-20);
          reply.textContent = answer;
          reply.hidden = false;
          notice.textContent = 'Pine replied.';
        }
        submittedText = field.value;
      } catch (error) {
        notice.textContent = 'Pine could not receive this draft. Your words are still here.';
      } finally {
        busy = false;
        send.disabled = false;
        field.disabled = false;
      }
    };
    [close, send].forEach(function (button) {
      button.style.cssText = 'background:#244432;color:#eef8f0;border:1px solid #63896d;border-radius:6px;padding:8px 12px;cursor:pointer;font:inherit;height:auto;min-height:36px;max-width:100%;white-space:normal;float:none;position:static';
      row.appendChild(button);
    });
    dialog.append(title, help, field, notice, reply, row);
    // Editing and selecting a draft must not trigger PiP playback shortcuts,
    // drag handlers, or click actions behind this modal.
    ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick',
     'keydown', 'keyup', 'keypress', 'wheel', 'contextmenu'].forEach(function (type) {
      dialog.addEventListener(type, function (event) { event.stopPropagation(); });
    });
    dialog.addEventListener('close', function () {
      if (root.pineDesktop && typeof root.pineDesktop.pinespeakLiveSetUiBlocked === 'function')
        Promise.resolve(root.pineDesktop.pinespeakLiveSetUiBlocked(false, 'conversation')).catch(function () {});
      if (priorFocus && priorFocus.isConnected) priorFocus.focus();
    });
    document.body.appendChild(dialog);
  }
  function setDraft(text) {
    text = String(text || '').trim();
    if (!text) throw Error('The transcript has no words to send.');
    if (text.length > 100000) throw Error('This draft is too long for one conversation message.');
    build();
    if (busy) throw Error('Pine is receiving the previous message. Try again shortly.');
    if (field.value.trim() && field.value !== submittedText && field.value.trim() !== text) {
      if (field.value.length + text.length + 2 > 100000) {
        throw Error('Close or shorten the existing conversation draft before adding another.');
      }
      field.value += '\n\n' + text;
      notice.textContent = 'Added to the existing draft. Review before sending.';
    } else {
      field.value = text;
      notice.textContent = 'Draft ready. Nothing has been sent.';
    }
    submittedText = null;
    reply.hidden = true;
    priorFocus = document.activeElement;
    if (!dialog.open) dialog.showModal();
    if (root.pineDesktop && typeof root.pineDesktop.pinespeakLiveSetUiBlocked === 'function')
      Promise.resolve(root.pineDesktop.pinespeakLiveSetUiBlocked(true, 'conversation')).catch(function () {});
    field.focus();
    return {staged: true, submitted: false};
  }
  root.PineSpeakConversationDraft = {setDraft: setDraft};
})(typeof window !== 'undefined' ? window : globalThis);
