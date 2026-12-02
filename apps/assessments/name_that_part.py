"""Load the trailer's "Name That Tool or Part" quizzes (nine trades, 15 pictures each).

The questions, answers and pictures come from the spreadsheet staff used on the
trailer kiosks. Each trade becomes a quiz category with a published question set
named "Name That Part". Running it again changes nothing.
"""
import json
from pathlib import Path

from django.utils import timezone
from django.utils.text import slugify

SEED_DIR = Path(__file__).resolve().parent / "seed_data" / "name_that_part"
SET_NAME = "Name That Part"
QUESTION_TEXT = "Name that tool or part."
PICTURE_FOLDER = "assessment_questions/name-that-part/"


def rows():
    return json.loads((SEED_DIR / "questions.json").read_text(encoding="utf-8"))


def bundled_picture(name):
    """Path of a picture shipped with the app, for a stored name like assessment_questions/name-that-part/x.png.

    The pictures travel with the code, so they work on every server and on the trailer
    without copying files (Render's deploy step cannot write to the disk)."""
    if not name.startswith(PICTURE_FOLDER):
        return None
    file_name = name[len(PICTURE_FOLDER):]
    if "/" in file_name or "\\" in file_name or file_name.startswith("."):
        return None
    path = SEED_DIR / file_name
    return path if path.suffix == ".png" and path.is_file() else None


def load(category_model, set_model, question_model, choice_model, item_model):
    """Create any missing category and set. Returns the number of sets created."""
    by_category = {}
    for row in rows():
        by_category.setdefault(row["category"], []).append(row)
    created = 0
    now = timezone.now()
    for order, (name, items) in enumerate(by_category.items(), start=1):
        category = category_model.objects.filter(name__iexact=name).first()
        if category is None:
            slug, n = slugify(name), 2
            while category_model.objects.filter(slug=slug).exists():
                slug, n = f"{slugify(name)}-{n}", n + 1
            category = category_model.objects.create(name=name, slug=slug, display_order=order, is_active=True)
        if set_model.objects.filter(category=category, name=SET_NAME).exists():
            continue
        last = set_model.objects.filter(category=category).order_by("-version").first()
        question_set = set_model.objects.create(
            category=category, name=SET_NAME, version=(last.version + 1) if last else 1,
            status="draft")
        for row in sorted(items, key=lambda r: r["number"]):
            question = question_model.objects.create(
                category=category, text=QUESTION_TEXT, difficulty="medium", is_active=True,
                image=PICTURE_FOLDER + row["image"])
            for position, text in enumerate(row["choices"]):
                choice_model.objects.create(question=question, text=text, display_order=position,
                                            is_correct=text.lower() == row["answer"].lower())
            item_model.objects.create(question_set=question_set, question=question, is_active=True)
        question_set.status = "published"
        question_set.published_at = now
        question_set.effective_at = now
        question_set.save(update_fields=("status", "published_at", "effective_at"))
        created += 1
    return created
