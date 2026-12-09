import json
import os
import numpy as np
from pathlib import Path
from PIL import Image
from PIL.PngImagePlugin import PngInfo

import piexif

# piexif 只接受 TAGS 白名单内的标签，且官方前端 parseExifData 只读 type==2(ASCII)。
# 这里预取 0th IFD 下所有 ASCII 标签，作为 extra_pnginfo 的可写标签池。
_WRITABLE_TAGS = {t for t, v in piexif.TAGS["0th"].items() if v.get("type") == 2}

import folder_paths
from nodes import PreviewImage

from .core import CATEGORY, BOOLEAN, METADATA_RAW, logger
from .SPImageSaveWithExtraMetadata import buildMetadata

# 支持格式的扩展名映射（与 SPImageSaveWithExtraMetadata 保持一致）
_EXT_MAP = {
    "png": "png",
    "jpg": "jpg",
    "jpeg": "jpg",
    "webp": "webp",
}


class SPPreviewImage(PreviewImage):
    """SP Preview Image (按文件类型预览)

    基于官方 PreviewImage，增加 file_type（png / jpg / webp）与 quality 参数，
    预览区按所选格式显示缩略图，并将输入图像原样透传为 IMAGE 输出。

    webp + 多张图片时，自动合并成单个 animated webp 预览，播放速度由 fps 控制。

    与纯预览不同：当 with_workflow 开启时，会把 prompt / extra_pnginfo 写入
    文件元数据（png 走 PngInfo，jpg/webp 走 EXIF），确保下载到的文件里带信息。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "file_type": (["png", "jpg", "webp"], {"default": "png"}),
                # quality / fps 的显示由前端 web/FileTypeDependentWidgets.js 按 file_type 控制：
                #   file_type 为 jpg / webp 时才显示 quality；为 webp 时才显示 fps。
                # 隐藏的 widget 仍会照常提交值（前端序列化只跳过 options.serialize === false），
                # 所以放在 required 不会因隐藏而缺参。
                "quality": ("INT", {"default": 100, "min": 1, "max": 100, "tooltip": "仅对 jpg / webp 生效"}),
                "fps": ("INT", {"default": 12, "min": 1, "max": 120,
                                "tooltip": "仅对 webp 生效（多张图片 + webp 时合并为动画）"}),
                "with_workflow": BOOLEAN,
            },
            "optional": {
                # extra_meta_key 必须排在 optional 第一位：
                # 隐藏依赖显示后 required 的顺序已固定，optional 的第一顺位留给它。
                # 注意：不能默认 "workflow" —— ComfyUI 注入的 extra_pnginfo["workflow"]
                # 是真实 UI 工作流，extra_meta_content 会按 extra_meta_key 合并进去，
                # 用 "workflow" 会把真实工作流整个覆盖掉（拖拽时无法还原工作流）。
                "extra_meta_key": ("STRING", {"default": "simple_prompt",
                                        "tooltip": "extra_meta_content 写入 extra_pnginfo 时使用的键名；"
                                                   "不要设为 workflow / prompt，以免覆盖真实工作流"}),
                "extra_meta_content": ("STRING", {
                    "default": "",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    CATEGORY = CATEGORY.MAIN.value + CATEGORY.IMAGE.value
    RETURN_TYPES = ("IMAGE", "METADATA_RAW")
    RETURN_NAMES = ("image", "Metadata RAW")
    OUTPUT_NODE = True

    FUNCTION = "execute"

    def execute(self, images=None, file_type="png", quality=100, fps=12,
                with_workflow=True, extra_meta_key="simple_prompt",
                extra_meta_content=None, prompt=None, extra_pnginfo=None):
        if images is None:
            logger.debug("Source: Empty on SPPreviewImage")
            return {
                "ui": {"images": []},
                "result": (None, {}),
            }

        if with_workflow is True:
            extra_pnginfo_new = extra_pnginfo.copy() if extra_pnginfo is not None else None
            prompt_new = prompt.copy() if prompt is not None else None
        else:
            extra_pnginfo_new = None
            prompt_new = None

        if extra_meta_content is not None and extra_meta_content != 'undefined' and str(extra_meta_content).strip() != '':
            try:
                extra_meta_content = {extra_meta_key: json.loads(extra_meta_content)}
            except Exception as e:
                logger.error(f"Error parsing extra_meta_content (it will send as string), error: {e}， extra_meta_content: {extra_meta_content}")
                extra_meta_content = {extra_meta_key: str(extra_meta_content)}

            if isinstance(extra_meta_content, dict):
                for k, v in extra_meta_content.items():
                    if extra_pnginfo_new is None:
                        extra_pnginfo_new = {}
                    extra_pnginfo_new[k] = v

        saved = self.save_images(
            images,
            prompt_new,
            extra_pnginfo_new,
            file_type=file_type,
            quality=quality,
            fps=fps,
        )

        results = saved["ui"]["images"]

        # 回读第一张图的元数据（供 Metadata RAW 输出）
        metadata = {}
        if results:
            first = results[0]
            image_path = str(Path(self.output_dir).joinpath(first["subfolder"], first["filename"]))
            try:
                _, _, metadata = buildMetadata(image_path)
            except Exception as e:
                logger.debug(f"buildMetadata failed, skip metadata: {e}")

        return {
            "ui": saved["ui"],
            "result": (images, metadata),
        }

    def save_images(self, images, prompt, extra_pnginfo,
                    file_type="png", quality=100, fps=12):
        """按指定格式保存图片（供预览区显示），并尽可能嵌入元数据。

        - png: PngInfo 写入 prompt / extra_pnginfo（与官方 PreviewImage 一致）
        - jpg / webp: piexif 写入 EXIF，格式对齐官方约定（prompt -> 0x0110，
          extra_pnginfo 各 key -> 0x010F 起递减，值形如 "key:{json}"）
        - webp 且输入多张图片: 不逐张落盘，而是合并成单个 animated webp，
          播放帧率由 fps 决定（预览区即动图效果）
        """
        file_type = (file_type or "png").lower()
        ext = _EXT_MAP.get(file_type, "png")

        filename_prefix = "ComfyUI" + self.prefix_append
        full_output_folder, filename, counter, subfolder, filename_prefix = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir, images[0].shape[1], images[0].shape[2]
        )

        # 多图 + webp → animated webp（单文件、可循环播放）
        if ext == "webp" and len(images) > 1:
            file = f"{filename}_{counter:05}_.{ext}"
            file_path = os.path.join(full_output_folder, file)
            self._save_animated_webp(
                images, file_path, prompt, extra_pnginfo, quality=quality, fps=fps
            )
            # "animated": (True,) 是前端识别动图的关键标志（与官方 Save Animated WEBP 一致），
            # 缺失时前端会按静态图渲染，只显示第一帧
            return {"ui": {
                "images": [{
                    "filename": file,
                    "subfolder": subfolder,
                    "type": self.type,
                }],
                "animated": (True,),
            }}

        results = list()
        for batch_number, image in enumerate(images):
            i = 255. * image.cpu().numpy()
            img = Image.fromarray(np.clip(i, 0, 255).astype(np.uint8))

            file = f"{filename}_{counter:05}_.{ext}"
            file_path = os.path.join(full_output_folder, file)

            if ext == "png":
                metadata = PngInfo()
                if prompt is not None:
                    metadata.add_text("prompt", json.dumps(prompt))
                if extra_pnginfo is not None:
                    for x in extra_pnginfo:
                        metadata.add_text(x, json.dumps(extra_pnginfo[x]))
                img.save(file_path, pnginfo=metadata, compress_level=4)
            else:
                # jpg / webp：通过 EXIF 嵌入元数据
                exif_bytes = self._build_exif_bytes(prompt, extra_pnginfo)
                has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
                if ext == "jpg" or not has_alpha:
                    # jpg 不支持 alpha；无 alpha 时统一转 RGB 以便写 EXIF
                    img = img.convert("RGB")
                else:
                    # webp 支持 alpha：保留 RGBA，透明区域不丢失
                    img = img.convert("RGBA")
                save_kwargs = {"quality": quality}
                if exif_bytes:
                    save_kwargs["exif"] = exif_bytes
                img.save(file_path, format=("JPEG" if ext == "jpg" else "WEBP"), **save_kwargs)

            results.append({
                "filename": file,
                "subfolder": subfolder,
                "type": self.type,
            })
            counter += 1

        return {"ui": {"images": results}}

    @staticmethod
    def _save_animated_webp(images, file_path, prompt, extra_pnginfo, quality=100, fps=12):
        """把多张 IMAGE 写成单个 animated webp。

        - 帧间隔 = 1000 / fps 毫秒，loop=0 表示无限循环
        - 任意一帧带 alpha 时整体统一 RGBA（透明不丢），否则统一 RGB
          （Pillow 的 webp 动画要求所有帧模式一致）
        - prompt / extra_pnginfo 仍以 EXIF 写入，只写一次
        """
        has_alpha = any(getattr(image, "shape", (0,))[-1] == 4 for image in images)

        frames = []
        for image in images:
            i = 255. * image.cpu().numpy()
            frame = Image.fromarray(np.clip(i, 0, 255).astype(np.uint8))
            frames.append(frame.convert("RGBA") if has_alpha else frame.convert("RGB"))

        fps = max(1, int(fps))
        duration = max(1, int(round(1000.0 / fps)))

        save_kwargs = {
            "format": "WEBP",
            "save_all": True,
            "append_images": frames[1:],
            "duration": duration,
            "loop": 0,
            "quality": int(max(1, min(100, int(quality)))),
        }

        exif_bytes = SPPreviewImage._build_exif_bytes(prompt, extra_pnginfo)
        if exif_bytes:
            # WebP 的 EXIF chunk 只存 TIFF 数据，去掉 "Exif\0\0" 前缀（与 Pillow 单帧逻辑一致）
            if exif_bytes.startswith(b"Exif\x00\x00"):
                exif_bytes = exif_bytes[6:]
            save_kwargs["exif"] = exif_bytes

        try:
            frames[0].save(file_path, **save_kwargs)
            logger.info(f"Animated webp saved: {file_path} ({len(frames)} frames @ {fps}fps)")
        except Exception as e:
            logger.error(f"Animated webp save failed ({e}), fallback to first frame as static webp")
            frames[0].save(file_path, format="WEBP", quality=save_kwargs["quality"])

    @staticmethod
    def _build_exif_bytes(prompt, extra_pnginfo):
        """构造 EXIF 字节串，格式对齐 ComfyUI 官方 webp 约定。

        官方前端解析 webp EXIF 时（comfyui_frontend_package 的 getFromWebpFile）
        对每个字符串值执行 ``key = value.slice(0, value.indexOf(':'))``，
        因此**必须**写成 ``key:value`` 形式。裸 JSON 会让前端把 JSON 内部的
        第一个冒号当成分隔符，解析不出 workflow / prompt —— 拖拽时只会新增
        一个 LoadImage 节点，而不是打开工作流。

        标签布局与官方 ``ImageSaveHelper._create_webp_metadata`` 保持一致：
          - 0x0110 (Model)          -> ``prompt:{json}``
          - 0x010F (Make) 起依次递减 -> ``{extra_pnginfo 的 key}:{json}``
        """
        exif_dict = {"0th": {}}
        if prompt is not None:
            exif_dict["0th"][0x0110] = "prompt:{}".format(json.dumps(prompt, ensure_ascii=True))

        if extra_pnginfo is not None:
            # 官方从 0x010F 起逐个递减。piexif 只接受白名单内的标签，
            # 因此按可用标签池依次分配，超出部分跳过并告警。
            tag = 0x010F
            skipped = []
            for key, value in extra_pnginfo.items():
                while tag >= 0x0100 and (tag in exif_dict["0th"] or tag not in _WRITABLE_TAGS):
                    tag -= 1
                if tag < 0x0100:
                    skipped.append(key)
                    continue
                exif_dict["0th"][tag] = "{}:{}".format(key, json.dumps(value, ensure_ascii=True))
                tag -= 1
            if skipped:
                logger.warn(f"extra_pnginfo keys skipped (no free EXIF tag): {skipped}")

        try:
            return piexif.dump(exif_dict)
        except Exception as e:
            logger.warn(f"EXIF dump failed, falling back to prompt-only: {e}")
            # 降级：只保留 prompt
            try:
                exif_dict = {"0th": {}}
                if prompt is not None:
                    exif_dict["0th"][0x0110] = "prompt:{}".format(json.dumps(prompt, ensure_ascii=True))
                return piexif.dump(exif_dict)
            except Exception as e2:
                logger.warn(f"EXIF dump failed even prompt-only, image will be saved without metadata: {e2}")
                return b""
