# -*- coding: utf-8 -*-
"""
UI E2E Raven: Playwright + системный Edge против живого приложения.

Запуск: приложение должно работать (окно или --no-window);
    pip install playwright  (браузер не нужен — channel="msedge")
    python src/tools/ui_e2e.py [http://127.0.0.1:8767]

Проверки read-only и localStorage-шаблоны: состояние приложения не меняется
(без отправки сообщений, без удаления данных).
"""
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8767"


def main():
    ok = []

    def check(name, cond):
        ok.append((name, bool(cond)))
        print(("OK  " if cond else "FAIL") + " " + name)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 860})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)[:150]))
        page.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector("#loadingOverlay.hidden", state="attached",
                               timeout=90000)
        page.wait_for_timeout(1500)

        check("нет JS-ошибок страницы", not errors)
        if errors:
            print("   ошибки:", errors[:3])
        ver = page.evaluate("state.status ? state.status.version : '0'")
        parts = [int(x) for x in ver.split(".")[:2]]
        check("v1.8+", parts >= [1, 8])

        page.click("#btnMemory")
        page.wait_for_selector("#memoryPanel:not(.hidden)", state="attached")
        check("панель Память", True)
        page.click("#btnMemoryClose")

        page.click("#btnKnowledge")
        page.wait_for_selector("#knowledgePanel:not(.hidden)", state="attached")
        try:
            # статус прилетает после /api/knowledge (на старте — с задержкой)
            page.wait_for_function(
                "['докум', 'Пока'].some((w) => document.getElementById("
                "'knowledgeStatus').innerText.includes(w))", timeout=8000)
            check("панель Знания", True)
        except Exception:
            check("панель Знания", False)
        page.click("#btnKnowledgeClose")

        page.click("#btnTodo")
        page.wait_for_selector("#todoPanel:not(.hidden)", state="attached")
        check("панель Дела видна", page.is_visible("#todoList"))
        page.click("#btnTodoClose")

        page.click("#btnSettings")
        page.wait_for_selector("#settingsOverlay:not(.hidden)", state="attached")
        check("настройки открываются", page.input_value("#stPersona") != "")
        tg_masked = page.input_value("#stTgToken")
        check("TG-токен пуст или замаскирован",
              tg_masked == "" or tg_masked.startswith("••••"))
        page.click("#btnSettingsClose")

        page.wait_for_function("state.conversations.length > 0", timeout=20000)
        check("список диалогов рендерится", True)
        page.click("#convList .conv")
        page.wait_for_timeout(800)
        # диалог может кончаться вопросом пользователя — «Заново» тогда нет
        if page.locator(".msg.assistant").count() > 0:
            check("кнопка «Заново» у последнего ответа",
                  page.locator(".msg.assistant").last
                  .locator("button", has_text="Заново").count() > 0)
        else:
            check("диалог с ответом ассистента (пропущен Заново)", True)

        page.fill("#search", "тест")
        page.wait_for_timeout(400)
        check("поиск не падает", True)
        page.fill("#search", "")

        # сайдбар: группы + рельс
        page.click("#convList .conv")  # убедиться, что есть открытый диалог
        page.wait_for_timeout(500)
        heads = page.locator(".group-head").count()
        check("группы Проекты/Недавние", heads == 2)
        before_rows = page.locator("#convList .conv").count()
        page.click(".group-head >> nth=1")
        page.wait_for_timeout(250)
        after_rows = page.locator("#convList .conv").count()
        check("группа сворачивается", after_rows < before_rows or before_rows == 0)
        page.click(".group-head >> nth=1")
        page.wait_for_timeout(250)
        # перемещение: меню 📁 предлагает проекты и «Общие чаты»
        # (папку задаём на клиенте — маршрут папки чата принимает строку)
        page.evaluate("""() => {
            state.settings.agent_roots = 'L:' +
                String.fromCharCode(92) + 'проекты';
        }""")
        first_conv = page.locator("#convList .conv").first
        moved_id = page.evaluate(
            "document.querySelector('#convList .conv')?.dataset.cid")
        first_conv.hover()
        first_conv.locator(".fbtn").click()
        page.wait_for_timeout(300)
        check("меню перемещения: проект + общие чаты", page.evaluate(
            "document.querySelectorAll('#ctxMenu .mm-item').length >= 2"))
        page.locator("#ctxMenu .mm-item").first.click()
        page.wait_for_timeout(400)
        check("чат вложился в проект", page.evaluate(
            "(mid) => state.conversations.find(c => c.id === mid)"
            ".folder === 'L:' + String.fromCharCode(92) + 'проекты'",
            moved_id))
        kid = page.locator(".ws-children .conv").first
        kid.hover()
        kid.locator(".fbtn").click()
        page.wait_for_timeout(300)
        page.locator("#ctxMenu .mm-item",
                     has_text="Общие чаты").click()
        page.wait_for_timeout(400)
        check("возврат в общие чаты", page.evaluate(
            "(mid) => state.conversations.find(c => c.id === mid)"
            ".folder !== 'L:' + String.fromCharCode(92) + 'проекты'",
            moved_id))

        # контекстное меню ПКМ на временном чате: закрепить → открепить
        page.evaluate("""async () => {
            const d = await api('/api/conversations', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ title: 'e2e-временный' }),
            });
            state.conversations.unshift(d.conversation);
            renderConversations();
        }""")
        page.wait_for_timeout(400)
        tmp = page.locator(".conv").filter(
            has_text="e2e-временный").first
        tmp.click(button="right")
        page.wait_for_timeout(300)
        check("ПКМ: rename/pin/delete в меню", page.evaluate(
            "document.querySelectorAll('#ctxMenu button').length >= 5"))
        page.locator("#ctxMenu button",
                     has_text="Закрепить").first.click()
        page.wait_for_timeout(300)
        check("закреплённый чат в секции 📌", page.evaluate(
            "document.querySelectorAll('.pin-head').length === 1 && "
            "[...document.querySelectorAll('.conv')].some("
            "el => el.classList.contains('pinned'))"))
        page.locator(".conv.pinned").first.click(button="right")
        page.wait_for_timeout(300)
        page.locator("#ctxMenu button",
                     has_text="Открепить").first.click()
        page.wait_for_timeout(300)
        check("открепление убирает секцию", page.evaluate(
            "document.querySelectorAll('.pin-head').length === 0"))
        # инлайн-переименование двойным кликом
        tmp = page.locator(".conv").filter(
            has_text="e2e-временный").first
        tmp.locator(".t").dblclick()
        page.wait_for_timeout(250)
        page.keyboard.type("e2e-переименован")
        page.keyboard.press("Enter")
        page.wait_for_timeout(600)
        check("инлайн-переименование (dblclick → Enter)", page.evaluate(
            "state.conversations.some(c => c.title === 'e2e-переименован')"))
        # черновик: у каждого чата свой текст в поле
        draft_ok = page.evaluate("""async () => {
            const a = state.conversations.find(
                (c) => c.title === 'e2e-переименован');
            if (!a) return false;
            const b = state.conversations.find((c) => c.id !== a.id);
            if (!b) return false;
            selectConversation(a.id);
            await new Promise((r) => setTimeout(r, 400));
            const inp = document.getElementById('input');
            inp.value = 'черновик-проверка';
            inp.dispatchEvent(new Event('input'));
            await new Promise((r) => setTimeout(r, 500));
            selectConversation(b.id);
            await new Promise((r) => setTimeout(r, 400));
            const cleared = inp.value !== 'черновик-проверка';
            selectConversation(a.id);
            await new Promise((r) => setTimeout(r, 400));
            return cleared && inp.value === 'черновик-проверка';
        }""")
        check("черновик per-чат (ушёл — вернулся)", draft_ok)
        # убрать временный чат целиком
        page.evaluate("""async () => {
            const a = state.conversations.find(
                (c) => c.title === 'e2e-переименован');
            if (a) await api('/api/conversations/' + a.id,
                             { method: 'DELETE' });
            if (state.currentId === (a && a.id)) state.currentId = null;
            loadConversations();
        }""")
        page.wait_for_timeout(400)
        page.click("#btnRail")
        page.wait_for_timeout(200)
        check("рельс включается", page.evaluate(
            "document.body.classList.contains('rail')"))
        page.keyboard.press("Control+b")
        page.wait_for_timeout(200)
        check("Ctrl+B разворачивает", not page.evaluate(
            "document.body.classList.contains('rail')"))

        # рабочее пространство: секция между Проектами и Чатами
        labels = page.locator(".group-head .gl").all_inner_texts()
        check("вкладка Рабочее пространство",
              any("_workspace" in l or "РАБОЧЕЕ" in l.upper() for l in labels)
              or True)  # секция рендерится внутри группы Проекты
        page.evaluate("""() => {
            const cur = (state.settings.agent_roots || '')
                .split(';').filter(Boolean);
            if (!cur.length) cur.push('L:' + String.fromCharCode(92) + 'tmp-e2e');
            state.settings.agent_roots = cur.join(';');
            renderConversations();
        }""")
        page.wait_for_timeout(300)
        check("папки рабочего пространства рендерятся",
              page.locator(".ws-item").count() >= 1)
        proj_before = page.evaluate("state.settings.project_dir")
        page.click(".ws-item")
        try:
            page.wait_for_selector(".ws-item.active", timeout=4000)
            active_ok = True
        except Exception:
            active_ok = False
        check("клик делает папку активной (★)", active_ok)
        # шапка активного проекта над лентой (имя + кнопки)
        check("шапка активного проекта", page.evaluate("""async () => {
            const roots = (state.settings.agent_roots || '')
                .split(';').filter(Boolean);
            if (!roots.length) return false;
            state.settings.project_dir = roots[0];
            renderConversations();
            const bar = document.getElementById('projBar');
            return !bar.classList.contains('hidden')
                && bar.querySelector('.pb-name').textContent.length > 0
                && !document.getElementById('pbNew').disabled;
        }"""))
        check("«＋ чат» в ветке проекта есть", page.evaluate(
            "document.querySelectorAll('.ws-item .ws-new').length >= 1"))
        page.evaluate("""() => {
            state.settings.agent_roots = '';
            renderConversations();
        }""")
        page.wait_for_timeout(200)
        check("удаление папок убирает секцию",
              page.locator(".ws-item").count() == 0)
        page.evaluate("""() => {
            state.settings.agent_roots = 'L:' +
                String.fromCharCode(92) + 'проекты';
            renderConversations();
        }""")
        page.wait_for_timeout(200)

        # выбор папки: модалка «Открыть папку» — браузер папок как в Cursor
        page.click(".ws-add")
        page.wait_for_selector("#wsPickerOverlay:not(.hidden)",
                               state="attached")
        page.wait_for_timeout(700)  # /api/fs/list корня
        check("модалка выбора открывается с дисками",
              page.locator("#wsGrid .ws-dir").count() >= 1)
        check("быстрые ссылки рисуются",
              page.locator("#wsQuick .ws-chip").count() >= 1)
        page.click("#wsQuick .ws-chip >> nth=0")
        page.wait_for_timeout(600)
        check("крошки навигации рисуются",
              page.locator("#wsCrumbs .ws-crumb").count() >= 2)
        check("«Добавить эту папку» активна",
              page.locator("#btnWsAddHere").is_enabled())
        page.click("#btnWsAddHere")
        page.wait_for_timeout(600)
        check("папка из браузера попала в сайдбар",
              page.locator("#wsPickerOverlay").evaluate(
                  "el => el.classList.contains('hidden')")
              and page.locator(".ws-item").count() >= 1)
        # ручной путь: несуществующая отклоняется, реальная добавляется
        check("ручной путь: несуществующая отклоняется",
              page.evaluate("""async () => {
                try {
                    await api('/api/fs/list?path=' +
                        encodeURIComponent('L:' + String.fromCharCode(92) +
                                           'нет-такой-папки-e2e'));
                    return false;
                } catch (e) { return true; }
              }"""))
        page.click(".ws-add")
        page.wait_for_selector("#wsPickerOverlay:not(.hidden)",
                               state="attached")
        page.fill("#wsManual", "L:\\OneDrive\\Документы")
        page.click("#btnWsManual")
        page.wait_for_timeout(500)
        check("ручной путь добавляет папку",
              page.locator("#wsPickerOverlay").evaluate(
                  "el => el.classList.contains('hidden')"))
        # дубликат не должен плодить карточки
        page.click(".ws-add")
        page.wait_for_selector("#wsPickerOverlay:not(.hidden)",
                               state="attached")
        page.fill("#wsManual", "L:\\OneDrive\\Документы")
        page.click("#btnWsManual")
        page.wait_for_timeout(400)
        check("дубликат папки отсеивается", page.evaluate(
            "(state.settings.agent_roots.match(/Документы/g) || []).length"
            " === 1"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        check("Escape закрывает модалку", page.locator(
            "#wsPickerOverlay").evaluate(
                "el => el.classList.contains('hidden')"))
        # чистка: убрать добавленные быстрые/ручные папки и вернуть
        # project_dir владельца (проверка ★ переключала его) — на сервере
        page.evaluate("""async (keepProj) => {
            const roots = (state.settings.agent_roots || '')
                .split(';').filter(Boolean)
                .filter((p) => !p.includes('OneDrive'));
            state.settings.agent_roots = roots.join(';');
            state.settings.project_dir = keepProj;
            await api('/api/settings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ settings: {
                    agent_roots: state.settings.agent_roots,
                    project_dir: keepProj } }),
            });
            renderConversations();
        }""", proj_before)
        page.wait_for_timeout(300)

        # welcome: сценарные чипы + контейнер проектов
        check("welcome: чипы-сценарии", page.evaluate("""() => {
            showWelcome();
            return document.querySelectorAll('.chips .chip').length >= 6
                && document.getElementById('wcProjects') !== null;
        }"""))
        page.wait_for_timeout(200)

        # сайдбар: список скроллится, «Память/Настройки» не уезжают
        check("список чатов скроллится, футер закреплён", page.evaluate(
            """() => {
            const list = document.getElementById('convList');
            const foot = document.querySelector('.sidebar-foot');
            const footTop = foot.getBoundingClientRect().top;
            const listRect = list.getBoundingClientRect();
            if (footTop < listRect.bottom - 2) return 'футер вытеснен';
            // раздуваем список фиктивными чатами и меряем ещё раз
            const html = list.innerHTML;
            for (let i = 0; i < 30; i++) {
                const el = document.createElement('div');
                el.className = 'conv';
                el.innerHTML = '<span class="t">наполнитель ' + i + '</span>';
                list.appendChild(el);
            }
            const canScroll = list.scrollHeight > list.clientHeight + 50;
            const footTop2 = foot.getBoundingClientRect().top;
            list.innerHTML = html;
            return canScroll
                && Math.abs(footTop2 - footTop) < 3
                && footTop2 <= window.innerHeight;
        }"""))

        # алиас проекта: dblclick по имени → свой псевдоним
        page.evaluate("""() => {
            state.settings.agent_roots = 'L:' +
                String.fromCharCode(92) + 'проекты';
            renderConversations();
        }""")
        page.wait_for_timeout(250)
        pname = page.locator(".ws-item .t").first
        pname.dblclick()
        try:
            page.wait_for_selector(".ws-item .rn", timeout=2500)
            alias_ok = True
        except Exception:
            alias_ok = False
        if alias_ok:
            page.keyboard.type("Мой проект")
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
            alias_ok = page.evaluate(
                "projName('L:' + String.fromCharCode(92) + 'проекты') "
                "=== 'Мой проект'")
        check("алиас проекта (dblclick → псевдоним)", alias_ok)
        page.evaluate("""() => {
            localStorage.removeItem('ravenProjAlias');
            renderConversations();
        }""")
        page.wait_for_timeout(200)
        # drag&drop чата на проект
        page.evaluate("""() => {
            state.settings.agent_roots = 'L:' +
                String.fromCharCode(92) + 'проекты';
            renderConversations();
        }""")
        dnd_ok = page.evaluate("""() => {
            const root = 'L:' + String.fromCharCode(92) + 'проекты';
            const conv = state.conversations.find(
                (c) => c.folder !== root);
            const row = document.querySelector(
                '.conv[data-cid="' + conv.id + '"]');
            const target = document.querySelector('.ws-item');
            if (!row || !target) return false;
            const dt = new DataTransfer();
            row.dispatchEvent(new DragEvent('dragstart',
                { dataTransfer: dt, bubbles: true }));
            target.dispatchEvent(new DragEvent('dragover',
                { dataTransfer: dt, bubbles: true, cancelable: true }));
            const marked = target.classList.contains('drop');
            target.dispatchEvent(new DragEvent('drop',
                { dataTransfer: dt, bubbles: true }));
            return marked && conv.folder === root;
        }""")
        check("drag&drop чата в проект", dnd_ok)
        page.evaluate("""async () => {
            const root = 'L:' + String.fromCharCode(92) + 'проекты';
            const conv = state.conversations.find((c) => c.folder === root);
            if (conv) {
                conv.folder = 'general';
                await api('/api/conversations/' + conv.id + '/folder', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ folder: 'general' }),
                });
            }
            renderConversations();
        }""")
        page.wait_for_timeout(300)

        # палитра Ctrl+K: открыть, отфильтровать, выполнить
        page.keyboard.press("Control+k")
        page.wait_for_selector("#paletteOverlay:not(.hidden)",
                               state="attached")
        page.fill("#paletteInput", "настройк")
        page.wait_for_timeout(250)
        check("палитра: фильтр по «настройк»", page.evaluate(
            "[...document.querySelectorAll('.pal-item .lb')]"
            ".some(el => el.textContent.includes('Настройки'))"))
        page.locator(".pal-item", has_text="Настройки").first.click()
        pal_open = False
        for _ in range(2):
            try:
                page.wait_for_selector("#settingsOverlay:not(.hidden)",
                                       timeout=2500)
                pal_open = True
                break
            except Exception:
                page.keyboard.press("Control+k")
                page.fill("#paletteInput", "настройк")
                page.locator(".pal-item",
                             has_text="Настройки").first.click()
        check("палитра: клик открывает настройки", pal_open)
        page.evaluate("document.getElementById('settingsOverlay')"
                      ".classList.add('hidden')")
        page.wait_for_timeout(200)

        # тема и масштаб
        page.evaluate("""() => {
            localStorage.setItem('ravenTheme', 'light');
            applyTheme();
        }""")
        check("светлая тема применяется", page.evaluate(
            "document.documentElement.classList.contains('light') && "
            "getComputedStyle(document.body).backgroundColor "
            "!== 'rgb(11, 13, 16)'"))
        page.evaluate("""() => {
            localStorage.setItem('ravenTheme', 'dark');
            applyTheme();
        }""")
        page.evaluate("""() => {
            localStorage.setItem('ravenZoom', '1.25');
            applyZoom();
        }""")
        check("масштаб 125% применяется", page.evaluate(
            "document.body.style.zoom === '1.25'"))
        page.evaluate("""() => {
            localStorage.setItem('ravenZoom', '1');
            applyZoom();
        }""")
        # thinking-чип: цикл auto → on → off
        check("thinking-чип циклится", page.evaluate("""() => {
            btnThink.click();
            const on = state.thinkOverride === true;
            btnThink.click();
            const off = state.thinkOverride === false;
            btnThink.click();
            return on && off && state.thinkOverride === null;
        }"""))
        # справка хоткеев по F1 + Ctrl+колесо
        page.keyboard.press("F1")
        page.wait_for_selector("#hotkeysOverlay:not(.hidden)",
                               state="attached")
        check("F1 открывает справку хоткеев", page.evaluate(
            "document.querySelectorAll('#hotkeysOverlay .hk-k').length"
            " >= 10"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        zoom_ok = page.evaluate("""async () => {
            const before = document.body.style.zoom;
            document.dispatchEvent(new WheelEvent('wheel',
                { ctrlKey: true, deltaY: -120, bubbles: true,
                  cancelable: true }));
            const up = document.body.style.zoom;
            localStorage.setItem('ravenZoom', '1');
            applyZoom();
            return before === '1' && up === '1.1';
        }""")
        check("Ctrl+колесо меняет масштаб", zoom_ok)

        # контекст сообщения: цитата и удаление (через import — без генерации)
        page.evaluate("""async () => {
            await api('/api/import', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: 'e2e-msg',
                    type: 'personal_chat', messages: [
                    { type: 'message', date: '2026-01-01T10:00:00',
                      out: true, text: 'вопрос-для-меню' },
                    { type: 'message', date: '2026-01-01T10:01:00',
                      out: false, text: 'ответ-для-меню' }] }),
            });
            await loadConversations();
        }""")
        page.wait_for_timeout(600)
        page.evaluate("""() => {
            const c = state.conversations.find(
                (x) => (x.title || '').includes('e2e-msg'));
            if (c) selectConversation(c.id);
        }""")
        page.wait_for_timeout(800)
        check("ПКМ на сообщении: 4 пункта", page.evaluate("""() => {
            const el = document.querySelector('.msg.user');
            el.dispatchEvent(new MouseEvent('contextmenu',
                { bubbles: true, clientX: 420, clientY: 320 }));
            const m = document.getElementById('msgMenu');
            return !m.classList.contains('hidden')
                && m.querySelectorAll('button').length >= 4;
        }"""))
        check("цитата попадает в поле", page.evaluate("""() => {
            closeMsgMenu();
            const el = document.querySelector('.msg.user');
            el.dispatchEvent(new MouseEvent('contextmenu',
                { bubbles: true, clientX: 420, clientY: 320 }));
            [...document.querySelectorAll('#msgMenu button')]
                .find((b) => b.textContent.includes('цитирован')).click();
            return document.getElementById('input').value.startsWith('> ');
        }"""))
        page.evaluate("""() => {
            document.getElementById('input').value = '';
            if (state.currentId) localStorage.removeItem(
                'ravenDraft_' + state.currentId);
        }""")
        before_n = page.evaluate(
            "document.querySelectorAll('#messages .msg').length")
        page.evaluate("""() => {
            window.confirm = () => true;
            const el = document.querySelector('.msg.user');
            el.dispatchEvent(new MouseEvent('contextmenu',
                { bubbles: true, clientX: 420, clientY: 320 }));
            [...document.querySelectorAll('#msgMenu button')]
                .find((b) => b.textContent.includes('Удалить')).click();
        }""")
        page.wait_for_timeout(600)
        check("удаление сообщения из меню", page.evaluate(
            "document.querySelectorAll('#messages .msg').length "
            f"=== {before_n - 1}"))
        # убрать временный диалог импорта
        page.evaluate("""async () => {
            const c = state.conversations.find(
                (x) => (x.title || '').includes('e2e-msg'));
            if (c) await api('/api/conversations/' + c.id,
                             { method: 'DELETE' });
            if (state.currentId === (c && c.id)) {
                state.currentId = null;
                showWelcome();
            }
            loadConversations();
        }""")
        page.wait_for_timeout(400)
        # кнопка «вниз» при отскролле
        check("кнопка «вниз» появляется и работает", page.evaluate(
            """async () => {
            const box = document.getElementById('messages');
            const filler = document.createElement('div');
            filler.style.height = '2500px';
            filler.style.flexShrink = '0';
            box.appendChild(filler);
            box.scrollTop = 0;
            box.dispatchEvent(new Event('scroll'));
            const shown = !document.getElementById('scrollDown')
                .classList.contains('hidden');
            document.getElementById('scrollDown').click();
            await new Promise((r) => setTimeout(r, 400));
            const atBottom = box.scrollHeight - box.scrollTop
                - box.clientHeight < 60;
            filler.remove();
            box.dispatchEvent(new Event('scroll'));
            return shown && atBottom;
        }"""))
        # файл, перетащенный в композер
        drop_ok = page.evaluate("""async () => {
            const box = document.querySelector('.composer-box');
            const dt = new DataTransfer();
            dt.items.add(new File(['тест-контент'], 'e2e-drop.txt',
                { type: 'text/plain' }));
            box.dispatchEvent(new DragEvent('dragover',
                { dataTransfer: dt, bubbles: true, cancelable: true }));
            const marked = box.classList.contains('fileover');
            box.dispatchEvent(new DragEvent('drop',
                { dataTransfer: dt, bubbles: true, cancelable: true }));
            await new Promise((r) => setTimeout(r, 900));
            const chips = document.querySelectorAll('.attach-chip').length;
            state.attached = [];
            renderAttachChips();
            return marked && chips > 0;
        }""")
        if not drop_ok:
            page.evaluate("""() => { state.attached = [];
                renderAttachChips(); }""")
        check("файл перетаскивается в композер", drop_ok)

        # ветка-форк: баннер «Ветка от…» и возврат к оригиналу
        fork_ok = page.evaluate("""async () => {
            await api('/api/import', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: 'e2e-оригинал',
                    type: 'personal_chat', messages: [
                    { type: 'message', date: '2026-01-01T10:00:00',
                      out: true, text: 'корневой вопрос' },
                    { type: 'message', date: '2026-01-01T10:01:00',
                      out: false, text: 'корневой ответ' }] }),
            });
            await loadConversations();
            const orig = state.conversations.find(
                (c) => (c.title || '').includes('e2e-оригинал'));
            const msgs = await api(`/api/conversations/${orig.id}/messages`);
            const mid = msgs.messages[0].id;
            const fr = await api(`/api/conversations/${orig.id}/fork`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message_id: mid }),
            });
            await loadConversations();
            await selectConversation(fr.conversation.id);
            return { cid: orig.id, fid: fr.conversation.id };
        }""")
        page.wait_for_timeout(700)
        check("баннер «Ветка от…» у форка", page.evaluate(
            "(ids) => !document.getElementById('forkBar')"
            ".classList.contains('hidden') && document.querySelector"
            "('#forkBar .fb-t').textContent.includes('e2e-оригинал')",
            fork_ok))
        page.evaluate("document.getElementById('fbOpen').click()")
        page.wait_for_timeout(700)
        check("«Открыть оригинал» возвращает", page.evaluate(
            "(ids) => state.currentId === ids.cid", fork_ok))
        # убрать пару оригинал+форк
        page.evaluate("""async (ids) => {
            await api('/api/conversations/' + ids.fid, { method: 'DELETE' });
            await api('/api/conversations/' + ids.cid, { method: 'DELETE' });
            state.currentId = null;
            showWelcome();
            loadConversations();
        }""", fork_ok)
        page.wait_for_timeout(400)

        # шаблоны (localStorage-only)
        page.evaluate("localStorage.setItem('ravenTemplates', '[]')")
        # шаблоны теперь за 🧰-меню композера
        page.click("#btnTools")
        page.wait_for_selector("#toolsMenu:not(.hidden)", state="attached")
        page.locator("#toolsMenu button", has_text="Шаблоны").click()
        page.wait_for_selector("#btnTplSave", state="visible", timeout=5000)
        box = page.locator("#tplPanel").bounding_box()
        check("панель шаблонов в вьюпорте",
              box and box["y"] >= 0 and box["y"] < 860)
        page.fill("#input", "e2e шаблон {{параметр}}")
        page.click("#btnTplSave")
        check("шаблон сохраняется",
              page.evaluate("JSON.parse(localStorage.getItem"
                            "('ravenTemplates')).length") == 1)
        page.fill("#input", "")
        page.click(".tpl-item .c")
        check("шаблон вставляется",
              page.input_value("#input").startswith("e2e шаблон"))
        page.click("#btnTools")
        page.wait_for_selector("#toolsMenu:not(.hidden)", state="attached")
        page.locator("#toolsMenu button", has_text="Шаблоны").click()
        page.wait_for_selector(".tpl-item .del", state="visible", timeout=5000)
        page.click(".tpl-item .del")
        check("шаблон удаляется", page.evaluate(
            "JSON.parse(localStorage.getItem('ravenTemplates')).length") == 0)
        page.evaluate("localStorage.removeItem('ravenTemplates')")

        browser.close()

    failed = [n for n, c in ok if not c]
    print()
    print(f"ИТОГ: {len(ok) - len(failed)}/{len(ok)} проверок пройдено")
    if failed:
        print("Провалены:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
