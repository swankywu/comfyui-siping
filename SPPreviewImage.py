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
                "quality": ("INT", {"default": 100, "min": 1, "max": 100, "tooltip": "仅对 jpg / webp 生效"}),
                "with_workflow": BOOLEAN,
                "meta_key": ("STRING", {"default": "workflow"}),
            },
            "optional": {
                "metadata_extra": ("STRING", {
                    "default": "",
                }),
                # fps 放在 optional 且排最后：
                # 1) 老 workflow / API 请求里没有该字段时不会触发 required_input_missing
                # 2) 排最后可避免新增 widget 导致老工作流 widgets_values 按位置错位
                "fps": ("INT", {
                    "default": 12,
                    "min": 1,
                    "max": 120,
                    "tooltip": "仅对 animated webp 生效（多张图片 + webp 时合并为动画）",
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
                with_workflow=True, meta_key="workflow",
                metadata_extra=None, prompt=None, extra_pnginfo=None):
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

        if metadata_extra is not None and metadata_extra != 'undefined' and str(metadata_extra).strip() != '':
            try:
                metadata_extra = {meta_key: json.loads(metadata_extra)}
            except Exception as e:
                logger.error(f"Error parsing metadata_extra (it will send as string), error: {e}， metadata_extra: {metadata_extra}")
                metadata_extra = {meta_key: str(metadata_extra)}

            if isinstance(metadata_extra, dict):
                for k, v in metadata_extra.items():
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
        - jpg / webp: piexif 把 prompt 写入 EXIF 271(Make)，
          extra_pnginfo 合并 JSON 写入 EXIF 270(ImageDescription)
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
