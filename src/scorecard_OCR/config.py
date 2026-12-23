from pathlib import Path
from typing import Final


PARSER_VERSION: Final[str] = "scorecard-ocr-v1"
MIN_TOKEN_CONFIDENCE: Final[float] = 0.80


class PathConfig:
    """Configuration settings for UFC scorecard OCR."""

    PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]

    INPUT_PATH: Path = (
        PROJECT_ROOT / "data/scorecards/scraped_scorecard_images/new_version_scorecards_v1/"
    )
    OUTPUT_PATH: Path = (
        PROJECT_ROOT / "data/scorecards/OCR_parsed_scorecards/parsed_scorecards_new_version.csv"
    )

    def validate_paths(self) -> None:
        """Validate for path existence"""

        if not self.INPUT_PATH.exists():
            raise ValueError(f"Input path does not exist: {self.INPUT_PATH}")
        self.OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
