import cv2
import numpy as np

def find_circle(
   image,
   num_rays: int = 64,
   edge_threshold: int = -1,
   blur_ksize: tuple = (9, 9),
   inward: bool = False,
   line_color: tuple = (0, 0, 255),
   vis_image = None,
   min_radius: float = 0.4,
   outlier_ratio: float = 0.2,
   outlier_color: tuple = (128, 128, 128)
):
   """
   Finds a circle in an image using radial ray-marching and algebraic circle fitting.

   :param image: Input BGR or grayscale image.
   :param num_rays: Number of radial rays cast around 360 degrees.
   :param edge_threshold: Intensity threshold on blurred grayscale to detect an edge.
   :param blur_ksize: Gaussian blur kernel size to suppress noise.
   :param inward: Search direction along each ray.
      True: march from image edges towards center.
      False: march from center outward (default).
   :param line_color: (B, G, R) color for ray lines drawn on the visualization image.
   :param vis_image: Optional image to draw lines onto. If None, draws on top of blurred grayscale.
   :param min_radius: Minimum radius as fraction of image height (rays start/stop here, ignoring center).
   :param outlier_ratio: Fraction of worst-fitting edge points to ignore (default 0.2 for 20%).
   :param outlier_color: (B, G, R) color for discarded outlier rays on the visualization image.
   :return: (cx, cy, cr, vis_image) rounded center coordinates, radius, and visualization image.
   """

   # convert to grayscale image if needed
   if len(image.shape) == 3:
      gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
   else:
      gray = image

   h, w = gray.shape
   x0, y0 = w / 2.0, h / 2.0  # Center of image as ray origin
   r_min_px = max(0, int(round(min_radius * h)))

   # Smooth high-frequency sensor noise
   blurred = cv2.GaussianBlur(gray, blur_ksize, 0)

   # Apply Otsu's thresholding to find optimal threshold for edge detection
   if edge_threshold == -1:
      edge_threshold, boolean_mask = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

   # Create or prepare visualization image on top of blurred grayscale
   if vis_image is None:
      vis_image = cv2.cvtColor(blurred, cv2.COLOR_GRAY2BGR)
   else:
      if not vis_image.flags.writeable:
         vis_image = vis_image.copy()

   angles = np.linspace(0, 2 * np.pi, num_rays, endpoint=False)

   edge_points = []
   ray_origins = []

   for theta in angles:
      cos_t = np.cos(theta)
      sin_t = np.sin(theta)

      # Determine maximum radius within image boundaries along this ray
      r_limits = []
      if cos_t > 0:
         r_limits.append((w - 1 - x0) / cos_t)
      elif cos_t < 0:
         r_limits.append(-x0 / cos_t)

      if sin_t > 0:
         r_limits.append((h - 1 - y0) / sin_t)
      elif sin_t < 0:
         r_limits.append(-y0 / sin_t)

      r_max = int(min(r_limits)) if r_limits else int(np.hypot(w, h))

      # Choose ray march range and ray origin based on direction
      if inward:
         r_range = range(r_max, r_min_px - 1, -1)
         origin = (int(round(x0 + r_max * cos_t)), int(round(y0 + r_max * sin_t)))
      else:
         r_range = range(r_min_px, r_max + 1)
         origin = (int(round(x0 + r_min_px * cos_t)), int(round(y0 + r_min_px * sin_t)))

      for r in r_range:
         x = int(round(x0 + r * cos_t))
         y = int(round(y0 + r * sin_t))

         # Boundary check
         if x < 0 or x >= w or y < 0 or y >= h:
            if inward:
               continue
            else:
               break

         if blurred[y, x] >= edge_threshold:
            edge_points.append((x, y))
            ray_origins.append(origin)
            break

   points = np.array(edge_points, dtype=np.float64)
   if len(points) < 3:
      raise ValueError("Fewer than 3 edge points detected; cannot fit circle.")

   def _fit_circle(pts):
      # Algebraic Circle Fit:
      # (x - cx)^2 + (y - cy)^2 = cr^2
      # Expands to: 2*cx*x + 2*cy*y + (cr^2 - cx^2 - cy^2) = x^2 + y^2
      px = pts[:, 0]
      py = pts[:, 1]
      A = np.column_stack([2 * px, 2 * py, np.ones_like(px)])
      b = px**2 + py**2
      solution, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
      c_x, c_y = solution[0], solution[1]
      c_r = np.sqrt(max(0.0, solution[2] + c_x**2 + c_y**2))
      return float(c_x), float(c_y), float(c_r)

   # Initial fit across all detected points
   cx, cy, cr = _fit_circle(points)

   # Ignore worst fitting points (outlier rejection)
   if outlier_ratio > 0.0 and len(points) > 3:
      num_keep = int(round(len(points) * (1.0 - outlier_ratio)))
      num_keep = max(3, min(len(points), num_keep))
      residuals = np.abs(np.hypot(points[:, 0] - cx, points[:, 1] - cy) - cr)
      sort_order = np.argsort(residuals)
      inlier_indices = set(sort_order[:num_keep])
      inliers = points[sort_order[:num_keep]]
      cx, cy, cr = _fit_circle(inliers)
   else:
      inlier_indices = set(range(len(points)))

   # Draw detected rays and edge points on vis_image
   for i, (orig, pt) in enumerate(zip(ray_origins, edge_points)):
      if i in inlier_indices:
         cv2.line(vis_image, orig, pt, line_color, 1)
         cv2.circle(vis_image, pt, 2, line_color, -1)
      else:
         cv2.line(vis_image, orig, pt, outlier_color, 1)
         cv2.drawMarker(vis_image, pt, outlier_color, cv2.MARKER_TILTED_CROSS, 4, 1)

   ref = min(h, w)
   cx = round(cx / ref, 4)
   cy = round(cy / ref, 4)
   cr = round(cr / ref, 4)

   return cx, cy, cr, vis_image

def compute_white_balance_and_gamma(
   image,
   lower_threshold: int = 20,
   upper_threshold: int = 240,
   sample_size: int = 0,
):
   """Calculates linear gain corrections and relative gamma curve adjustments

   from non-saturated gradient pixels.
   """
   # Load image in BGR format
   bgr = image

   # use whole image for samples
   if sample_size <= 0:
      sample_size = bgr.shape[0] * bgr.shape[1]

   # Convert to float64
   b = bgr[:, :, 0].astype(np.float64)
   g = bgr[:, :, 1].astype(np.float64)
   r = bgr[:, :, 2].astype(np.float64)

   # 1. Mask valid pixels:
   # Create circular mask
   h, w = b.shape
   circular_mask = np.zeros((h, w), dtype=np.uint8)
   center_x = w // 2
   center_y = h // 2
   radius = min(h, w) // 2
   cv2.circle(circular_mask, (center_x, center_y), radius, 255, thickness=-1)

   # Exclude saturated pixels (>= upper_threshold) and sensor floor noise (<= lower_threshold)
   valid_mask = (
      (r > lower_threshold)
      & (r < upper_threshold)
      & (g > lower_threshold)
      & (g < upper_threshold)
      & (b > lower_threshold)
      & (b < upper_threshold)
      & (circular_mask > 0)
   )

   r_vals = r[valid_mask]
   g_vals = g[valid_mask]
   b_vals = b[valid_mask]

   if len(g_vals) < 100:
      raise ValueError(
         "Insufficient non-saturated pixels found in the specified range."
      )

   # Subsample if pixel count is very large for faster regression
   if len(g_vals) > sample_size:
      idx = np.random.choice(len(g_vals), size=sample_size, replace=False)
      r_vals, g_vals, b_vals = r_vals[idx], g_vals[idx], b_vals[idx]

   # 2. Simple Linear Balance (Gray World / Mean ratio on gradient)
   # Target: g_mean / c_mean
   g_mean = np.mean(g_vals)
   linear_gain_r = g_mean / np.mean(r_vals)
   linear_gain_g = 1.0
   linear_gain_b = g_mean / np.mean(b_vals)

   # 3. Log-linear regression for Gamma Curve Divergence
   ln_g = np.log(g_vals)
   ln_r = np.log(r_vals)
   ln_b = np.log(b_vals)

   # Fit ln(R) = m_r * ln(G) + b_r
   A_g = np.column_stack([ln_g, np.ones_like(ln_g)])
   (m_r, b_r), _, _, _ = np.linalg.lstsq(A_g, ln_r, rcond=None)
   (m_b, b_b), _, _, _ = np.linalg.lstsq(A_g, ln_b, rcond=None)

   # Relative gamma corrections needed to match Green:
   # Target is m = 1.0
   gamma_corr_r = 1.0 / m_r
   gamma_corr_g = 1.0
   gamma_corr_b = 1.0 / m_b

   return {
      "linear_gains": {"R": float(linear_gain_r), "G": float(linear_gain_g), "B": float(linear_gain_b)},
      "measured_gamma_ratio": {"R/G": float(m_r), "G/G": 1.0, "B/G": float(m_b)},
      "gamma_corrections": {
         "gamma_R_mult": float(gamma_corr_r),
         "gamma_G_mult": float(gamma_corr_g),
         "gamma_B_mult": float(gamma_corr_b),
      },
      "pixel_count": len(g_vals),
   }

def get_exposure_factor(image, target_max=0.95, percentile=99.8):
   """Adjusts the exposure of an image based on the maximum pixel intensity."""
   current_max = np.percentile(image, percentile) / 255.0
   if current_max == 0:
      return image, 1.0  # Avoid division by zero
   exposure_factor = target_max / current_max
   return exposure_factor

def is_overexposed(image, percentile=99, threshold=0.95):
   """Checks if the image is overexposed based on a threshold."""
   exposure_value = np.percentile(image, percentile)
   return exposure_value > threshold * 255