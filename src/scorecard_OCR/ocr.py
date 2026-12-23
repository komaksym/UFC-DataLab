import importlib
import json
import logging
from dataclasses import dataclass, field
from multiprocessing import Pool
from pathlib import Path
from typing import Callable, List, Optional, Sequence

import pandas as pd  # type: ignore[import-untyped]
from tqdm import tqdm

if __package__:
    from .config import MIN_TOKEN_CONFIDENCE, PARSER_VERSION, PathConfig
    from .observations import (
        STATE_QUARANTINED,
        ScorecardObservation,
        build_observation_from_ocr_result,
        build_parse_failure_observation,
        extract_date,
        is_total_text,
        parse_judge_score,
    )
else:  # pragma: no cover - direct script execution
    from config import (  # type: ignore[import-not-found, no-redef]
        MIN_TOKEN_CONFIDENCE,
        PARSER_VERSION,
        PathConfig,
    )
    from observations import (  # type: ignore[import-not-found, no-redef]
        STATE_QUARANTINED,
        ScorecardObservation,
        build_observation_from_ocr_result,
        build_parse_failure_observation,
        extract_date,
        is_total_text,
        parse_judge_score,
    )


DEFAULT_NUM_WORKERS = 8

__all__ = [
    "DEFAULT_NUM_WORKERS",
    "FightData",
    "MIN_TOKEN_CONFIDENCE",
    "PARSER_VERSION",
    "extract_date",
    "is_total_text",
    "parse_image",
    "parse_image_observation",
    "process_scorecard_observations",
    "process_scorecards",
    "read_images",
    "save_observations",
    "save_results",
]


@dataclass
class FightData:
    """Data class to store fight information."""

    red_fighter_name: str = "-"
    blue_fighter_name: str = "-"
    date: str = "-"
    red_fighter_total_pts: List[str] = field(default_factory=list)
    blue_fighter_total_pts: List[str] = field(default_factory=list)

    def to_list(self) -> List:
        """Converts the data class to a list format."""

        return [
            self.red_fighter_name,
            self.blue_fighter_name,
            self.date,
            self.red_fighter_total_pts,
            self.blue_fighter_total_pts,
        ]

    def validate(self) -> bool:
        """Validate names, date, and equal-length numeric judge-score vectors.

        Judge-score vectors are variable-length; both fighters must have the
        same number of numeric totals with no placeholders.
        """

        try:
            if not _is_present_value(self.red_fighter_name) or not _is_present_value(
                self.blue_fighter_name
            ):
                return False
            if not _is_present_value(self.date):
                return False
            red_pts = self.red_fighter_total_pts
            blue_pts = self.blue_fighter_total_pts
            if not red_pts or len(red_pts) != len(blue_pts):
                return False
            return all(parse_judge_score(score) is not None for score in [*red_pts, *blue_pts])

        except Exception as e:
            logging.error(f"Validation failed: {str(e)}")
            return False


def _is_present_value(value: str) -> bool:
    return bool(value and value.strip() and value.strip() != "-")


def _run_paddleocr(image_path: str) -> object:
    """Run PaddleOCR lazily so importing this module does not require it."""

    paddleocr_module = importlib.import_module("paddleocr")
    paddleocr_cls = getattr(paddleocr_module, "PaddleOCR")
    ocr = paddleocr_cls(use_angle_cls=False, lang="en")
    return ocr.ocr(image_path, cls=False)


def parse_image_observation(
    image_path: str,
    *,
    ocr_runner: Optional[Callable[[str], object]] = None,
) -> ScorecardObservation:
    """Parse an image into an auditable observation.

    OCR engine failures and malformed OCR output are returned as quarantined
    observations instead of raising, so raw evidence stays reviewable.
    """

    try:
        raw_result = ocr_runner(image_path) if ocr_runner is not None else _run_paddleocr(image_path)
    except Exception as exc:
        return build_parse_failure_observation(
            image_path,
            f"OCR engine failed for {image_path}: {type(exc).__name__}: {exc}",
        )
    return build_observation_from_ocr_result(image_path, raw_result)


def parse_image(image_path: str) -> FightData:
    """Parse the image into the legacy FightData container.

    Raises ValueError when the observation is quarantined so the legacy batch
    path fails loudly; use parse_image_observation for reviewable failures.
    """

    observation = parse_image_observation(image_path)
    if observation.record_state == STATE_QUARANTINED:
        failed_codes = ", ".join(observation.failed_check_codes) or "unknown"
        detail = observation.parse_error or "observation failed validation checks"
        raise ValueError(f"Error processing {image_path}: {detail} [{failed_codes}]")

    return FightData(
        red_fighter_name=observation.red_fighter_name or "-",
        blue_fighter_name=observation.blue_fighter_name or "-",
        date=observation.raw_date or "-",
        red_fighter_total_pts=list(observation.red_judge_totals),
        blue_fighter_total_pts=list(observation.blue_judge_totals),
    )


def read_images(folder_path: Path) -> List[str]:
    """Read image paths from a folder."""

    return [str(file) for file in folder_path.glob("*.jpg")]


def save_results(collected_results: List[FightData], save_path: Path) -> pd.DataFrame:
    """Create a container where the results will be stored
    and specify the Path"""

    results_df = pd.DataFrame(
        collected_results,
        columns=[
            "red_fighter_name",
            "blue_fighter_name",
            "date",
            "red_fighter_total_pts",
            "blue_fighter_total_pts",
        ],
    )

    # Path, output directory, save
    output_path = Path(save_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    results_df.to_csv(output_path, index=False)
    logging.info(f"Results saved to {output_path}")

    return results_df


def save_observations(
    observations: Sequence[ScorecardObservation],
    save_path: Path,
) -> Path:
    """Write auditable observations as deterministic JSON Lines."""

    output_path = Path(save_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        for observation in observations:
            handle.write(json.dumps(observation.to_dict(), ensure_ascii=False, sort_keys=True))
            handle.write("\n")
    logging.info(f"Observations saved to {output_path}")
    return output_path


def process_scorecard_observations(
    input_path: Path,
    output_path: Optional[Path] = None,
    num_workers: int = DEFAULT_NUM_WORKERS,
) -> List[ScorecardObservation]:
    """Parse every scorecard image into reviewable observations."""

    try:
        images: List[str] = read_images(input_path)
        logging.info(f"Found {len(images)} images to process")
    except Exception:
        raise ValueError(f"Error reading images at {input_path}")

    if num_workers > 1 and len(images) > 1:
        with Pool(num_workers) as pool:
            observations = [
                result
                for result in tqdm(
                    pool.imap(parse_image_observation, images),
                    total=len(images),
                    desc="Processing images",
                )
            ]
    else:
        observations = [parse_image_observation(image) for image in tqdm(images, desc="Processing images")]

    if output_path is not None:
        save_observations(observations, output_path)
    return observations


def process_scorecards(
    input_path: Path, output_path: Path, num_workers: int = DEFAULT_NUM_WORKERS
) -> pd.DataFrame:
    """Main function to process scorecard images."""

    try:
        try:
            images: List[str] = read_images(input_path)
            print(images)
            logging.info(f"Found {len(images)} images to process")

        except Exception:
            raise ValueError(f"Error reading images at {input_path}")

        collected_results = []

        with Pool(num_workers) as pool:
            for result in tqdm(pool.imap(parse_image, images), total=len(images), desc="Processing images"):
                # Process results as they complete
                collected_results.append(result)

        # Saving results
        return save_results(collected_results, output_path)

    except Exception as e:
        logging.error(f"Error in main processing: {str(e)}")
        raise


if __name__ == "__main__":
    try:
        path_config: PathConfig = PathConfig()
        path_config.validate_paths()
        process_scorecards(path_config.INPUT_PATH, path_config.OUTPUT_PATH)

    except Exception as e:
        logging.error(f"Application failed: {e}")
