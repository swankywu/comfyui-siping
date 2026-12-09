import { app } from "/scripts/app.js";

// SPPreviewImage / SPImageSaveWithExtraMetadata：
// 按 file_type 的当前值决定 quality / fps 是否显示（依赖显示）。
//
//   file_type ∈ { jpg, webp }  → 显示 quality，否则隐藏
//   file_type === webp         → 显示 fps，否则隐藏
//
// 实现依据（ComfyUI 前端 1.59）：
//   - widget.hidden 的 setter 会写进 widget._visibility.suppression.byExtension，
//     canvas / vueNode / panel 三种界面都据此抑制渲染；
//   - occupiesCanvasRow 同样看 suppression.byExtension，所以隐藏后不占行、节点高度随之收缩；
//   - prompt 构造只跳过 options.serialize === false，**不看 hidden** ——
//     隐藏的 widget 值仍会照常提交，所以 quality / fps 放在 required 也不会缺参。
//
// 隐藏时保留 widget 的值（不改动 value），切回可见格式时原值恢复。

const TARGET_NODES = new Set([
  "siping_SPPreviewImage",
    "siping_SPImageSaveWithExtraMetadata",
]);

// 各 widget 的显示条件：返回 true 表示"该显示"
const VISIBILITY_RULES = {
    quality: (fileType) => fileType === "jpg" || fileType === "webp",
    fps: (fileType) => fileType === "webp",
};

function getWidget(node, name) {
    return node.widgets?.find((w) => w.name === name);
}

function getFileType(node) {
    const w = getWidget(node, "file_type");
    return String(w?.value ?? "png").toLowerCase();
}

/** 高度重排：内容高度为准，但不覆盖用户手动拖过的高度。 */
function relayout(node) {
    if (typeof node.setSize !== "function" || typeof node.computeSize !== "function") {
        return;
    }
    const computedH = node.computeSize()?.[1];
    if (computedH == null || !node.size) return;

    const userH = node.__userHeight;
    // 用户手动拖过：尊重用户高度，但不小于内容最小高度
    const targetH = userH != null ? Math.max(userH, computedH) : computedH;
    if (targetH === node.size[1]) return;

    node.__clampLock = true;
    try {
        node.setSize([node.size[0], targetH]);
    } finally {
        node.__clampLock = false;
    }
}

/** 按 file_type 当前值刷新各受控 widget 的显示状态。返回是否有变化。 */
function applyVisibility(node) {
    const fileType = getFileType(node);
    let changed = false;

    for (const [name, shouldShow] of Object.entries(VISIBILITY_RULES)) {
        const widget = getWidget(node, name);
        if (!widget) continue;

        const hide = !shouldShow(fileType);
        if (widget.hidden !== hide) {
            widget.hidden = hide;
            changed = true;
        }
    }

    if (changed) {
        relayout(node);
    }
    return changed;
}

/** 包一层 file_type widget 的 callback，值变化后立即刷新依赖显示。 */
function hookFileTypeCallback(node) {
    const widget = getWidget(node, "file_type");
    if (!widget || widget.__spVisibilityHooked) return;
    widget.__spVisibilityHooked = true;

    const original = widget.callback;
    widget.callback = function (...args) {
        const r = original ? original.apply(this, args) : undefined;
        applyVisibility(node);
        return r;
    };
}

app.registerExtension({
    name: "comfyui-siping.FileTypeDependentWidgets",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (!TARGET_NODES.has(nodeData.name)) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;
            hookFileTypeCallback(this);
            applyVisibility(this);
            return r;
        };

        // 载入 / 粘贴工作流时 widgets_values 才会就位，需要在 configure 之后再算一次
        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            const r = onConfigure ? onConfigure.apply(this, arguments) : undefined;
            hookFileTypeCallback(this);
            requestAnimationFrame(() => applyVisibility(this));
            return r;
        };
    },
});
