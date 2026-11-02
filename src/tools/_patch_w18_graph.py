# -*- coding: utf-8 -*-
"""Волна 18 UI2: интерактивный граф — клик по узлу, фильтр, превью слияния."""
import io

p = "app.js"
s = io.open(p, encoding="utf-8").read()

# 1) в initMemoryGraph: raycast-клик + фильтр + видимость типов
old = '''  $("graphStats").textContent =
    `узлов ${nodes.length} · связей ${links.length}`;'''
new = '''  $("graphStats").textContent =
    `узлов ${nodes.length} · связей ${links.length}`;

  // клик по узлу → карточка воспоминания
  const ray = new THREE.Raycaster();
  const mouse = new THREE.Vector2();
  let picked = null;
  function showNodeCard(n) {
    picked = n;
    const card = $("graphNodeCard");
    card.classList.remove("hidden");
    card.innerHTML =
      `<div class="nc-kind">${n.kind} · ${new Date(n.ts * 1000)
        .toLocaleString("ru-RU")}</div>` +
      `<div class="nc-text">${n.label}</div>` +
      `<div class="nc-btns">` +
      `<button id="ncCopy">Копировать</button>` +
      `<button id="ncOpen">В панели памяти</button>` +
      `<button id="ncDel" class="danger">Удалить</button></div>`;
    $("ncCopy").onclick = () => navigator.clipboard.writeText(n.label);
    $("ncOpen").onclick = () => {
      $("btnMemory").click();
    };
    $("ncDel").onclick = async () => {
      if (!confirm("Удалить это воспоминание?")) return;
      try {
        await api("/api/memories/" + n.id, { method: "DELETE" });
        card.classList.add("hidden");
        scene.remove(n.mesh);
        scene.remove(n.sprite);
        n.mesh.visible = false;
        n.sprite.visible = false;
        showToast("Воспоминание удалено", "🕸");
        loadMemories();
      } catch (e) { showToast("Не удалось удалить: " + e.message, "⚠"); }
    };
  }
  canvas.addEventListener("click", (e) => {
    if (!graphState) return;
    const rect = canvas.getBoundingClientRect();
    mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    ray.setFromCamera(mouse, camera);
    const hit = ray.intersectObjects(
      nodes.filter((n) => n.mesh.visible).map((n) => n.mesh));
    if (hit.length) showNodeCard(hit[0].object.userData.node);
    else $("graphNodeCard").classList.add("hidden");
  });

  // фильтр по типам: чекбоксы скрывают узлы и их подписи
  function applyKindFilter() {
    const off = new Set(
      [...document.querySelectorAll("#graphOverlay .graph-filter input")]
        .filter((c) => !c.checked).map((c) => c.dataset.kind));
    for (const n of nodes) {
      const vis = !off.has(n.kind);
      if (n.mesh) n.mesh.visible = vis;
      if (n.sprite) n.sprite.visible = vis;
      n.hidden = !vis;
    }
  }
  document.querySelectorAll("#graphOverlay .graph-filter input")
    .forEach((c) => { c.addEventListener("change", applyKindFilter); });
  applyKindFilter();'''
assert s.count(old) == 1, "stats anchor"
s = s.replace(old, new)

# 2) links в frame() рисуют только видимые пары
old = '''    const arr = graphState.linePos;
    links.forEach((l, i) => {'''
new = '''    const arr = graphState.linePos;
    const visLinks = links.filter((l) => l.s.mesh && l.t.mesh &&
      l.s.mesh.visible !== false && l.t.mesh.visible !== false);
    visLinks.forEach((l, i) => {'''
assert s.count(old) == 1
s = s.replace(old, new)
old = '''      arr[i * 6 + 5] = l.t.pos.z;
    });
    graphState.lineGeo.attributes.position.needsUpdate = true;'''
new = '''      arr[i * 6 + 5] = l.t.pos.z;
    });
    graphState.lineGeo.setDrawRange(0, visLinks.length * 2);
    graphState.lineGeo.attributes.position.needsUpdate = true;'''
assert s.count(old) == 1
s = s.replace(old, new)

# 3) 🧹 превью: показать, что сольётся, подтвердить, потом слить
old = '''$("btnMemoryConsolidate").onclick = async () => {
  $("btnMemoryConsolidate").textContent = "🧹 …";
  try {
    const res = await api("/api/memory_consolidate", { method: "POST" });
    showToast("Слито почти-дублей: " + (res.merged || 0), "🧹");
    loadMemories();
  } catch (e) { showToast("Консолидация: " + e.message, "⚠"); }
  $("btnMemoryConsolidate").textContent = "🧹";
};'''
new = '''$("btnMemoryConsolidate").onclick = async () => {
  $("btnMemoryConsolidate").textContent = "🧹 …";
  try {
    const prev = await api("/api/memory_consolidate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preview: true }),
    });
    const pairs = prev.pairs || [];
    if (!pairs.length) {
      showToast("Почти-дублей не найдено", "🧹");
      return;
    }
    const list = pairs.slice(0, 6).map(
      (p) => `• «${p.keep.slice(0, 40)}» ← «${p.drop.slice(0, 40)}»`).join("\\n");
    if (!confirm(`Найдено почти-дублей: ${pairs.length}. Слить, оставив "
      + "самые полные формулировки?\\n\\n` + list)) return;
    const res = await api("/api/memory_consolidate", { method: "POST" });
    showToast("Слито почти-дублей: " + (res.merged || 0), "🧹");
    loadMemories();
  } catch (e) { showToast("Консолидация: " + e.message, "⚠"); }
  $("btnMemoryConsolidate").textContent = "🧹";
};'''
assert s.count(old) == 1, "consolidate ui"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("app.js: интерактивный граф + превью слияния")
