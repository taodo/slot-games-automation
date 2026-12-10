"""Visual regression and baseline screenshot comparison for slot game chrome/HUD."""

from pathlib import Path
import shutil

import numpy as np
from PIL import Image, ImageChops


ROOT = Path(__file__).resolve().parents[1]
BASELINES_DIR = ROOT / 'baselines'

# Default dynamic regions (normalized 0..1 inside game iframe) masked out during comparison:
# 1) central reel window (random slot symbols & win banners)
# 2) top-left game clock/session timer (changes every minute)
DEFAULT_REEL_MASK = (0.14, 0.18, 0.86, 0.80)
DEFAULT_CLOCK_MASK = (0.00, 0.00, 0.12, 0.14)
DEFAULT_DYNAMIC_MASKS = (DEFAULT_REEL_MASK, DEFAULT_CLOCK_MASK)


def _crop_to_iframe(img, iframe_box=None):
    if not iframe_box:
        return img.convert('RGB')
    w, h = img.size
    left = max(0, int(iframe_box.get('x', 0)))
    top = max(0, int(iframe_box.get('y', 0)))
    right = min(w, int(left + iframe_box.get('width', w)))
    bottom = min(h, int(top + iframe_box.get('height', h)))
    if right <= left or bottom <= top:
        return img.convert('RGB')
    return img.crop((left, top, right, bottom)).convert('RGB')


def _apply_dynamic_masks(arr, mask_boxes=DEFAULT_DYNAMIC_MASKS):
    """Zero out dynamic regions (reels, clock) on a copy of an RGB numpy array."""
    masked = arr.copy()
    if not mask_boxes:
        return masked
    h, w = masked.shape[:2]
    for box in mask_boxes:
        if not box or len(box) != 4:
            continue
        x1 = max(0, int(w * box[0]))
        y1 = max(0, int(h * box[1]))
        x2 = min(w, int(w * box[2]))
        y2 = min(h, int(h * box[3]))
        masked[y1:y2, x1:x2] = 0
    return masked


def compare_with_baseline(
    game_slug,
    label,
    screenshot_path,
    iframe_box=None,
    baselines_root=None,
    diff_out_path=None,
    update_baseline=False,
    similarity_threshold=0.85,
    mask_box=DEFAULT_REEL_MASK,
    extra_masks=(DEFAULT_CLOCK_MASK,),
):
    """Compare a captured screenshot against a stored baseline (masking dynamic reels).

    Returns dict with keys: status ('PASS'|'FAIL'|'BASELINE_SAVED'), similarity, diff_ratio,
    baseline_path, diff_image, detail.
    """
    src = Path(screenshot_path)
    b_root = Path(baselines_root) if baselines_root else BASELINES_DIR
    b_dir = b_root / str(game_slug)
    b_dir.mkdir(parents=True, exist_ok=True)
    b_path = b_dir / f'{label}.png'

    cur_img = _crop_to_iframe(Image.open(src), iframe_box=iframe_box)

    if update_baseline or not b_path.exists():
        cur_img.save(b_path)
        return {
            'status': 'BASELINE_SAVED',
            'similarity': 1.0,
            'diff_ratio': 0.0,
            'baseline_path': str(b_path),
            'diff_image': None,
            'detail': f'Saved visual baseline to {b_path.name}',
        }

    base_img = Image.open(b_path).convert('RGB')
    if base_img.size != cur_img.size:
        cur_resized = cur_img.resize(base_img.size, Image.Resampling.BILINEAR)
    else:
        cur_resized = cur_img

    all_masks = tuple(m for m in ((mask_box,) + tuple(extra_masks or ())) if m)
    arr_base = _apply_dynamic_masks(np.asarray(base_img, dtype=np.float32), mask_boxes=all_masks)
    arr_cur = _apply_dynamic_masks(np.asarray(cur_resized, dtype=np.float32), mask_boxes=all_masks)

    # Compute normalized L1 difference only over unmasked chrome/HUD pixels
    h, w = arr_base.shape[:2]
    mask = np.ones((h, w), dtype=bool)
    for mbox in all_masks:
        x1 = max(0, int(w * mbox[0]))
        y1 = max(0, int(h * mbox[1]))
        x2 = min(w, int(w * mbox[2]))
        y2 = min(h, int(h * mbox[3]))
        mask[y1:y2, x1:x2] = False

    valid_pixels = max(1, int(mask.sum()))
    pixel_diff = np.abs(arr_base - arr_cur).mean(axis=2) / 255.0
    diff_ratio = float(pixel_diff[mask].sum() / valid_pixels)
    similarity = round(max(0.0, 1.0 - diff_ratio), 4)
    passed = similarity >= float(similarity_threshold)

    diff_img_name = None
    if not passed and diff_out_path:
        diff_p = Path(diff_out_path)
        diff_p.parent.mkdir(parents=True, exist_ok=True)
        diff_vis = ImageChops.difference(base_img, cur_resized)
        diff_vis.save(diff_p)
        diff_img_name = diff_p.name

    return {
        'status': 'PASS' if passed else 'FAIL',
        'similarity': similarity,
        'diff_ratio': round(diff_ratio, 4),
        'baseline_path': str(b_path),
        'diff_image': diff_img_name,
        'detail': f'Visual HUD/chrome similarity={similarity:.4f} (threshold={similarity_threshold})',
    }
