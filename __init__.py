# 导入两个节点文件中的类
from .LTXResolution import LTXResolution
from .ParseFilePath import ParseFilePath
from .GetImagePath import GetImagePathAndName
from .GetVideoFileName import GetVideoFileName
from .VideoMergeLossless import VideoMergeLossless
from .SPImageSaveWithExtraMetadata import SPImageLoadWithMetadata 
from .SPImageSaveWithExtraMetadata import SPImageSaveWithExtraMetadata
from .LoadPromptsFromDir import LoadPromptsFromDir
from .SPEmpty import SPEmpty
from .LanguageSelect import LanguageSelect
from .SPLoadLoRA import SPLoadLoRA
from .SPLoadDiffusionModel import SPLoadDiffusionModel
from .SPCropImageWithAlpha import SPCropImageWithAlpha
from .SPVideo60FPS import SPVideo60FPS
from .SPPreviewText import SPPreviewText
from .SPCaptureVideoFrame import SPCaptureVideoFrame
from .SPCutVideo import SPCutVideo
from .SPImageFlip import SPImageFlip
from .SPCropVideo import SPCropVideo
from .SPPreviewImage import SPPreviewImage
from .SPDrawBBoxes import SPDrawBBoxes
from .SPBBoxesToMask import SPBBoxesToMask
from .SPScaleDownTotalPixels import SPScaleDownTotalPixels

# 声明前端扩展目录：ComfyUI 0.3x+ 只有显式导出 WEB_DIRECTORY
# （或 pyproject.toml 的 [tool.comfy] web）才会把 web/ 下的 JS 注册给浏览器
WEB_DIRECTORY = "./web"


# 汇总所有节点的注册信息（关键）
NODE_CLASS_MAPPINGS = {
    # 格式："节点显示标识": 节点类名
    "siping_ParseFilePath": ParseFilePath,
    "siping_GetImagePathAndName": GetImagePathAndName,
    "siping_GetVideoFileName": GetVideoFileName,
    "siping_VideoMergeLossless": VideoMergeLossless,
    "siping_LTXResolution": LTXResolution,
    "siping_SPImageLoadWithMetadata": SPImageLoadWithMetadata,
    "siping_SPImageSaveWithExtraMetadata": SPImageSaveWithExtraMetadata,
    "siping_LoadPromptsFromDir": LoadPromptsFromDir,
    "siping_SPEmpty": SPEmpty,
    "siping_LanguageSelect": LanguageSelect,
    "siping_SPLoadLoRA": SPLoadLoRA,
    "siping_SPLoadDiffusionModel": SPLoadDiffusionModel,
    "siping_SPCropImageWithAlpha": SPCropImageWithAlpha,
    "siping_SPVideo60FPS": SPVideo60FPS,
    "siping_SPPreviewText": SPPreviewText,
    "siping_SPCaptureVideoFrame": SPCaptureVideoFrame,
    "siping_SPCutVideo": SPCutVideo,
    "siping_SPImageFlip": SPImageFlip,
    "siping_SPCropVideo": SPCropVideo,
    "siping_SPPreviewImage": SPPreviewImage,
    "siping_SPDrawBBoxes": SPDrawBBoxes,
    "siping_SPBBoxesToMask": SPBBoxesToMask,
    "siping_SPScaleDownTotalPixels": SPScaleDownTotalPixels,

}

# 汇总节点在界面上显示的名称
NODE_DISPLAY_NAME_MAPPINGS = {
    "siping_ParseFilePath": "SP Parse File Path (拆分路径)",
    "siping_GetImagePathAndName": "SP Get Image Path & Name (获取图片路径和文件名)",
    "siping_GetVideoFileName": "SP Get Video File Name (获取视频文件名)",
    "siping_VideoMergeLossless": "SP VideoMerge Lossless (无损合并)",
    "siping_LTXResolution": "SP LTX Resolution (LTX 分辨率)",
    "siping_SPImageLoadWithMetadata": "SP Load Image (带元数据)",
    "siping_SPImageSaveWithExtraMetadata": "SP Save Image (带元数据)",
    "siping_LoadPromptsFromDir": "SP Load Prompts From Dir (按目录加载提示词)",
    "siping_SPEmpty": "SP Empty (透传占位)",
    "siping_LanguageSelect": "SP Language Select (语言选择)",
    "siping_SPLoadLoRA": "SP Load LoRA (带过滤)",
    "siping_SPLoadDiffusionModel": "SP Load Diffusion Model (带过滤)",
    "siping_SPCropImageWithAlpha": "SP Crop Image With Alpha (保留 Alpha)",
    "siping_SPVideo60FPS": "SP Video 60FPS (高帧率转 60fps)",
    "siping_SPPreviewText": "SP Preview Text (文本预览)",
    "siping_SPCaptureVideoFrame": "SP Capture Video Frame (截取视频帧)",
    "siping_SPCutVideo": "SP Cut Video (截取视频片段)",
    "siping_SPImageFlip": "SP Image Flip (图片翻转)",
    "siping_SPCropVideo": "SP Crop Video (裁剪/旋转/翻转视频)",
    "siping_SPPreviewImage": "SP Preview Image (按文件类型预览)",
    "siping_SPDrawBBoxes": "SP Draw BBoxes (中文/自动换行)",
    "siping_SPBBoxesToMask": "SP BBoxes To Mask (转掩码)",
    "siping_SPScaleDownTotalPixels": "SP Scale Down Total Pixels (按总像素缩小/只缩不放)",
}

# 可选：声明这是一个ComfyUI自定义节点模块
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]