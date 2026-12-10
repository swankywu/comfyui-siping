import math

import torch
import comfy.utils


class SPScaleDownTotalPixels:
    """按“总像素数（megapixels）”缩小图片，只缩不放，输出始终按 resolution_steps 对齐。

    与官方 Scale Image to Total Pixels 的区别：
    - 官方节点是双向的：目标总像素大于当前像素时会放大。
    - 本节点只做缩小：缩放系数被限制为 <= 1.0（min(scale_by, 1.0)），
      绝不放大，避免把已经足够小的图反复插值放大导致画质劣化、显存暴涨。
    - 官方在目标像素 >= 当前像素时原样输出，不做任何对齐；
      本节点**无论是否超限都会向下对齐**到 resolution_steps 的整数倍，
      保证输出尺寸永远是 steps 的倍数（便于下游 VAE / latent 的整除要求）。

    参数与官方保持一致（image / upscale_method / megapixels / resolution_steps）：
    - megapixels：目标总像素（百万像素为单位，1.0 = 1024*1024 像素）。
    - resolution_steps：输出宽高按该值的整数倍对齐（1 = 不对齐）。

    对齐采用向下取整（floor），保证对齐后的尺寸永远不会超过原图尺寸，
    严格满足“只缩不放”。若原图本身已是对齐尺寸且无需缩放，则原样透传（不插值）。
    """

    upscale_methods = ["nearest-exact", "bilinear", "area", "bicubic", "lanczos"]

    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "image": ("IMAGE",),
                "upscale_method": (s.upscale_methods,),
                "megapixels": ("FLOAT", {"default": 1.0, "min": 0.01, "max": 16.0, "step": 0.01}),
                "resolution_steps": ("INT", {"default": 1, "min": 1, "max": 256, "step": 1}),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("image",)
    FUNCTION = "scale_down"
    CATEGORY = "image/transform"
    DESCRIPTION = "Scale an image down to a target total pixel count (megapixels). Never upscales. Output width/height are always floored to multiples of resolution_steps, even when the image is already below the target, so output is always step-aligned and never larger than the input."

    def scale_down(self, image, upscale_method, megapixels, resolution_steps):
        if not isinstance(image, torch.Tensor):
            image = torch.as_tensor(image)

        samples = image.movedim(-1, 1)  # (B, C, H, W)
        src_h, src_w = samples.shape[2], samples.shape[3]

        megapixels = max(0.01, float(megapixels))
        steps = max(1, int(resolution_steps))

        total = megapixels * 1024 * 1024
        # 只缩不放：缩放系数上限锁死在 1.0，未超限时等价于“不缩放但仍对齐”
        scale_by = min(1.0, math.sqrt(total / (src_w * src_h)))

        # 向下取整对齐到 steps 的整数倍，保证结果不超过原图尺寸
        width = math.floor(src_w * scale_by / steps) * steps
        height = math.floor(src_h * scale_by / steps) * steps

        # 尺寸过小、向下取整后变成 0 时，退回到 steps（但仍不超过原图）
        if width < 1:
            width = min(steps, src_w)
        if height < 1:
            height = min(steps, src_h)

        width = min(int(width), src_w)
        height = min(int(height), src_h)

        # 尺寸未变化（含原图本身已对齐的情况）：原样透传，避免无谓插值
        if width == src_w and height == src_h:
            return (image,)

        s = comfy.utils.common_upscale(samples, width, height, upscale_method, "disabled")
        s = s.movedim(1, -1)
        return (s,)
