import fnmatch
import os
import random
import json
import piexif

# piexif 只接受 TAGS 白名单内的标签，且官方前端 parseExifData 只读 type==2(ASCII)。
# 这里预取 0th IFD 下所有 ASCII 标签，作为 extra_pnginfo 的可写标签池。
_WRITABLE_TAGS = {t for t, v in piexif.TAGS["0th"].items() if v.get("type") == 2}

import hashlib
from datetime import datetime
import torch
import numpy as np
from pathlib import Path
from PIL import Image, ImageOps
from PIL.ExifTags import TAGS, GPSTAGS, IFD
from PIL.PngImagePlugin import PngImageFile, PngInfo
from PIL.JpegImagePlugin import JpegImageFile
from PIL.WebPImagePlugin import WebPImageFile
from nodes import PreviewImage, SaveImage
import folder_paths

from .core import CATEGORY, CONFIG, BOOLEAN, METADATA_RAW, TEXTS, logger, get_size

# subfolders based on: https://github.com/catscandrive/comfyui-imagesubfolders
class SPImageLoadWithMetadata:
    def __init__(self):
        pass

    @classmethod
    def INPUT_TYPES(cls):
        input_dir = folder_paths.get_input_directory()

        exclude_files = {"Thumbs.db", "*.DS_Store", "desktop.ini", "*.lock" }
        exclude_folders = {"clipspace", ".*"}

        file_list = []

        for root, dirs, files in os.walk(input_dir, followlinks=True):
            # Exclude specific folders
            dirs[:] = [d for d in dirs if not any(fnmatch.fnmatch(d, exclude) for exclude in exclude_folders)]
            files = [f for f in files if not any(fnmatch.fnmatch(f, exclude) for exclude in exclude_files)]


            for file in files:
                relpath = os.path.relpath(os.path.join(root, file), start=input_dir)
                # fix for windows
                relpath = relpath.replace("\\", "/")
                file_list.append(relpath)

        return {
            "required": {
                "image": (sorted(file_list), {"image_upload": True})
            },
        }

    CATEGORY = CATEGORY.MAIN.value + CATEGORY.IMAGE.value
    RETURN_TYPES = ("IMAGE", "MASK", "JSON", "METADATA_RAW")
    RETURN_NAMES = ("image", "mask", "prompt", "Metadata RAW")
    OUTPUT_NODE = True

    FUNCTION = "execute"

    def execute(self, image):
        image_path = folder_paths.get_annotated_filepath(image)

        imgF = Image.open(image_path)
        img, prompt, metadata = buildMetadata(image_path)
        if imgF.format == 'WEBP':
            # Use piexif to extract EXIF data from WebP image
            try:
              exif_data = piexif.load(image_path)
              prompt, metadata = self.process_exif_data(exif_data)
            except ValueError:
              prompt = {}

        img = ImageOps.exif_transpose(img)
        image = img.convert("RGB")
        image = np.array(image).astype(np.float32) / 255.0
        image = torch.from_numpy(image)[None,]
        if 'A' in img.getbands():
            mask = np.array(img.getchannel('A')).astype(np.float32) / 255.0
            mask = 1. - torch.from_numpy(mask)
        else:
            mask = torch.zeros((64, 64), dtype=torch.float32, device="cpu")

        return image, mask.unsqueeze(0), prompt, metadata

    def process_exif_data(self, exif_data):
        metadata = {}
        zero = exif_data.get('0th') or {}

        # 新格式（对齐官方）：每个 ASCII 值写成 "key:value"，
        # prompt 在 0x0110，extra_pnginfo 的各个 key 从 0x010F 起递减。
        # 旧格式（本次修复前）：271=prompt、270=extra_pnginfo，均为裸 JSON。
        # 两种都兼容，按 "key:value" 前缀优先解析。
        for tag, raw in zero.items():
            if not isinstance(raw, (bytes, bytearray)):
                continue
            try:
                text = raw.decode('utf-8')
            except Exception:
                continue

            key, _, value = text.partition(':')
            # 前缀必须是合法标识符风格，避免把裸 JSON 内部的冒号误判为分隔符
            if key and key.replace('_', '').replace('-', '').isalnum() and not key.lstrip().startswith(('{', '[', '"')):
                try:
                    metadata[key] = json.loads(value)
                except Exception:
                    metadata[key] = value
            else:
                # 裸 JSON：按旧布局推断
                if tag == 271:
                    try:
                        metadata['prompt'] = json.loads(text)
                    except Exception:
                        metadata['prompt'] = text
                elif tag == 270:
                    try:
                        parsed = json.loads(text)
                    except Exception:
                        metadata['workflow'] = text
                        continue
                    # 旧版把整个 extra_pnginfo 合并写进 270
                    if isinstance(parsed, dict) and 'workflow' in parsed:
                        metadata['workflow'] = parsed['workflow']
                    else:
                        metadata['workflow'] = parsed

        metadata.update(exif_data)
        return metadata

    @classmethod
    def IS_CHANGED(cls, image):
        image_path = folder_paths.get_annotated_filepath(image)
        m = hashlib.sha256()
        with open(image_path, 'rb') as f:
            m.update(f.read())
        return m.digest().hex()

    @classmethod
    def VALIDATE_INPUTS(cls, image):
        if not folder_paths.exists_annotated_filepath(image):
            return "Invalid image file: {}".format(image)

        return True


class SPImageSaveWithExtraMetadata(SaveImage):
    def __init__(self):
        super().__init__()
        self.data_cached = None
        self.data_cached_text = None

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                # if it is required, in next node does not receive any value even the cache!
                "image": ("IMAGE",),
                "filename_prefix": ("STRING", {"default": "ComfyUI"}),
                "file_type": (["png", "jpg", "webp"], {"default": "png"}),
                # quality / fps 的显示由前端 web/FileTypeDependentWidgets.js 按 file_type 控制：
                #   file_type 为 jpg / webp 时才显示 quality；为 webp 时才显示 fps。
                # 隐藏的 widget 仍会照常提交值（前端序列化只跳过 options.serialize === false），
                # 所以放在 required 不会因隐藏而缺参。
                "quality": ("INT", {"default": 92, "min": 1, "max": 100, "tooltip": "仅对 jpg / webp 生效"}),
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
    RETURN_TYPES = ("METADATA_RAW",)
    RETURN_NAMES = ("Metadata RAW",)
    OUTPUT_NODE = True

    FUNCTION = "execute"

    def execute(self, image=None, filename_prefix="ComfyUI", file_type="png", quality=92, fps=12,
                with_workflow=True, extra_meta_key="simple_prompt", extra_meta_content=None, prompt=None, extra_pnginfo=None):
        if image is not None:
            if with_workflow is True:
                # prompt / extra_pnginfo 在外部调用时可能为 None，需先兜底再 copy
                extra_pnginfo_new = extra_pnginfo.copy() if extra_pnginfo is not None else None
                prompt = prompt.copy() if prompt is not None else None
            else:
                extra_pnginfo_new = None
                prompt = None

            if extra_meta_content is not None and extra_meta_content != 'undefined' and str(extra_meta_content).strip() != '':
                try:
                    # extra_meta_content = json.loads(f"{{{extra_meta_content}}}") // a fix?
                    extra_meta_content = {extra_meta_key:json.loads(extra_meta_content)}
                except Exception as e:
                    logger.error(f"Error parsing extra_meta_content (it will send as string), error: {e}， extra_meta_content: {extra_meta_content}")
                    extra_meta_content = {extra_meta_key: str(extra_meta_content)}

                if isinstance(extra_meta_content, dict):
                    for k, v in extra_meta_content.items():
                        if extra_pnginfo_new is None:
                            extra_pnginfo_new = {}

                        extra_pnginfo_new[k] = v

            saved = self._save_images(image, filename_prefix, prompt, extra_pnginfo_new, file_type, quality, fps=fps)

            image = saved["ui"]["images"][0]
            image_path = Path(self.output_dir).joinpath(image["subfolder"], image["filename"])
            img, promptFromImage, metadata = buildMetadata(image_path)

            # saved 的 json 直接作为 data，subfolder 等字段原样透传，与官方 SaveImage 结构一致
            data = saved
            data["result"] = (metadata,)

        else:
            logger.debug("Source: Empty on CImageSaveWithExtraMetadata")
            data = {
                "ui": {"images": []},
                "result": ({},),
            }

        return data

    # 支持格式的扩展名映射
    _EXT_MAP = {
        "png": "png",
        "jpg": "jpg",
        "jpeg": "jpg",
        "webp": "webp",
    }

    def _save_images(self, images, filename_prefix, prompt, extra_pnginfo, file_type="png", quality=92, fps=12):
        """按指定格式保存图片，并尽可能嵌入元数据。

        - png: 通过 PngInfo 写入 prompt / extra_pnginfo（与 ComfyUI 原生 SaveImage 一致）
        - jpg / webp: 通过 piexif 写入 EXIF，格式对齐官方约定（prompt -> 0x0110，
          extra_pnginfo 各 key -> 0x010F 起递减，值形如 "key:{json}"）
        - webp 且输入多张图片: 合并成单个 animated webp，帧率由 fps 决定
        """
        file_type = (file_type or "png").lower()
        ext = self._EXT_MAP.get(file_type, "png")

        filename_prefix += self.prefix_append
        dir_path, basefilename, counter, subfolder, filename_prefix = folder_paths.get_save_image_path(
            filename_prefix, self.output_dir, images[0].shape[1], images[0].shape[2]
        )

        # 多图 + webp → animated webp（单文件、可循环播放）
        if ext == "webp" and len(images) > 1:
            file = f"{basefilename}_{counter:05}_.{ext}"
            file_path = os.path.join(dir_path, file)
            self._save_animated_webp(
                images, file_path, prompt, extra_pnginfo, quality=quality, fps=fps
            )
            # "animated": (True,) 是前端识别动图的关键标志（与官方 Save Animated WEBP 一致），
            # 缺失时前端会按静态图渲染，只显示第一帧
            return {"ui": {
                "images": [{
                    "filename": file,
                    "subfolder": subfolder,
                    "type": "output",
                }],
                "animated": (True,),
            }}

        results = []
        for image in images:
            i = 255. * image.cpu().numpy()
            img = Image.fromarray(np.clip(i, 0, 255).astype(np.uint8))

            filename = f"{basefilename}_{counter:05}_.{ext}"
            file_path = os.path.join(dir_path, filename)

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
                "filename": filename,
                "subfolder": subfolder,
                "type": "output",
            })
            counter += 1

        return {"ui": {"images": results}}

    @staticmethod
    def _save_animated_webp(images, file_path, prompt, extra_pnginfo, quality=92, fps=12):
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

        exif_bytes = SPImageSaveWithExtraMetadata._build_exif_bytes(prompt, extra_pnginfo)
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



def buildMetadata(image_path):
    if Path(image_path).is_file() is False:
        raise Exception(TEXTS.FILE_NOT_FOUND.value)

    img = Image.open(image_path)

    metadata = {}
    prompt = {}

    metadata["fileinfo"] = {
        "filename": Path(image_path).as_posix(),
        "resolution": f"{img.width}x{img.height}",
        "date": str(datetime.fromtimestamp(os.path.getmtime(image_path))),
        "size": str(get_size(image_path)),
    }

    # only for png files
    if isinstance(img, PngImageFile):
        metadataFromImg = img.info

        # for all metadataFromImg convert to string (but not for workflow and prompt!)
        for k, v in metadataFromImg.items():
            # from ComfyUI
            if k == "workflow":
                try:
                    metadata["workflow"] = json.loads(metadataFromImg["workflow"])
                except Exception as e:
                    logger.warn(f"Error parsing metadataFromImg 'workflow': {e}")

            # from ComfyUI
            elif k == "prompt":
                try:
                    metadata["prompt"] = json.loads(metadataFromImg["prompt"])

                    # extract prompt to use on metadataFromImg
                    prompt = metadata["prompt"]
                except Exception as e:
                    logger.warn(f"Error parsing metadataFromImg 'prompt': {e}")

            else:
                try:
                    # for all possible metadataFromImg by user
                    metadata[str(k)] = json.loads(v)
                except Exception as e:
                    logger.debug(f"Error parsing {k} as json, trying as string: {e}")
                    try:
                        metadata[str(k)] = str(v)
                    except Exception as e:
                        logger.debug(f"Error parsing {k} it will be skipped: {e}")

    if isinstance(img, JpegImageFile):
        exif = img.getexif()

        for k, v in exif.items():
            tag = TAGS.get(k, k)
            if v is not None:
                metadata[str(tag)] = str(v)

        for ifd_id in IFD:
            try:
                if ifd_id == IFD.GPSInfo:
                    resolve = GPSTAGS
                else:
                    resolve = TAGS

                ifd = exif.get_ifd(ifd_id)
                ifd_name = str(ifd_id.name)
                metadata[ifd_name] = {}

                for k, v in ifd.items():
                    tag = resolve.get(k, k)
                    metadata[ifd_name][str(tag)] = str(v)

            except KeyError:
                pass

    # webp：通过 piexif 读取 EXIF（保存节点写入的 prompt / workflow 等）
    if isinstance(img, WebPImageFile):
        try:
            exif_data = piexif.load(str(image_path))
            for ifd_name in ("0th", "Exif", "GPS", "Interop", "1st"):
                ifd = exif_data.get(ifd_name)
                if not ifd:
                    continue
                resolve = GPSTAGS if ifd_name == "GPS" else TAGS
                for k, v in ifd.items():
                    if v is None:
                        continue
                    tag = str(resolve.get(k, k))
                    value = v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
                    # 新格式为 "key:value"（对齐官方前端约定），需先剥掉 key 前缀再解析 JSON；
                    # 旧格式为裸 JSON，直接解析即可。
                    key, sep, rest = value.partition(":")
                    if sep and key and key.replace('_', '').replace('-', '').isalnum() \
                            and not key.lstrip().startswith(('{', '[', '"')):
                        value = rest
                        # 同时按真实 key 存一份，便于下游按名取用
                        try:
                            metadata[key] = json.loads(rest)
                        except Exception:
                            metadata[key] = rest
                    try:
                        metadata[tag] = json.loads(value)
                    except Exception:
                        metadata[tag] = value
        except Exception as e:
            logger.debug(f"Error reading EXIF from WebP: {e}")


    return img, prompt, metadata


def buildPreviewText(metadata):
    text = f"File: {metadata['fileinfo']['filename']}\n"
    text += f"Resolution: {metadata['fileinfo']['resolution']}\n"
    text += f"Date: {metadata['fileinfo']['date']}\n"
    text += f"Size: {metadata['fileinfo']['size']}\n"
    return text
