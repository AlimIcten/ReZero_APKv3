"""Exact chapter identities, ordering and evidence-based legacy interpretation."""
from dataclasses import dataclass
from decimal import Decimal
import re


@dataclass(frozen=True)
class ChapterKey:
    number: int
    suffix: str = ''

    @classmethod
    def parse(cls, value):
        match = re.fullmatch(r'(\d+)(?:\.(\d+)|([A-Za-z]))?', str(value).strip())
        if not match:
            raise ValueError('Bölüm kimliği 0, 11.5 veya 75B biçiminde olmalı')
        fraction, letter = match.group(2), match.group(3)
        # Non-zero decimal spelling remains exact: .1 and .10 can be distinct
        # source tokens. Never round them or merge a letter into a decimal.
        suffix = ('.' + fraction if fraction and any(c != '0' for c in fraction)
                  else letter.upper() if letter else '')
        return cls(int(match.group(1)), suffix)

    def __str__(self):
        return f'{self.number}{self.suffix}'

    @property
    def sort_key(self):
        if not self.suffix:
            return self.number, 0, Decimal(0), ''
        if self.suffix.startswith('.'):
            return self.number, 1, Decimal('0' + self.suffix), self.suffix
        return self.number, 2, Decimal(ord(self.suffix) - ord('A') + 1), self.suffix


def normalize_chapter_key(value):
    return str(ChapterKey.parse(value))


def chapter_sort_key(value):
    return ChapterKey.parse(value).sort_key


def chapter_in_range(value, start, end, include_trailing=False):
    key, first, last = (ChapterKey.parse(item) for item in (value, start, end))
    upper = (last.number + 1, 0, Decimal(0), '')
    return first.sort_key <= key.sort_key and (
        key.sort_key < upper if include_trailing and not last.suffix and first != last
        else key.sort_key <= last.sort_key)


def fallback_range(start, end):
    first, last = ChapterKey.parse(start), ChapterKey.parse(end)
    if first.sort_key > last.sort_key:
        raise ValueError('Bölüm aralığının sonu başlangıçtan önce olamaz')
    if first == last:
        return [str(first)]
    if first.suffix or last.suffix:
        raise ValueError('Ara/harfli bölüm aralığı için kaynak fihristi gerekli')
    return [str(number) for number in range(first.number, last.number + 1)]


def split_chapter_id(chapter_id):
    match = re.fullmatch(r'arc(\d+)_chapter(.+?)(?:~(?:exact|wct|syosetu))*', chapter_id)
    if not match:
        return None
    try:
        return int(match.group(1)), normalize_chapter_key(match.group(2))
    except ValueError:
        return None


def legacy_chapter_key(value):
    """Only for recognizing old persisted aliases, never ordering new data."""
    text = str(value).strip()
    letter = re.fullmatch(r'(\d+)([A-Za-z])', text)
    if letter:
        return f'{int(letter.group(1))}.{ord(letter.group(2).upper()) - ord("A") + 1}'
    number = float(text)
    return str(int(number)) if number.is_integer() else f'{number:.2f}'.rstrip('0').rstrip('.')


def resolve_legacy_key(stored_key, original_title='', source_url=''):
    """Use explicit chapter tokens as evidence; never guess a lost letter."""
    tokens = []
    title = re.search(r'\b(?:Chapter|Ch\.?)\s*(\d+(?:\.\d+)?[A-Za-z]?)(?![\w.])', original_title, re.I)
    url = re.search(r'chapter-(\d+(?:[.-]\d+)?[A-Za-z]?)(?![\w.])', source_url, re.I)
    for match in (title, url):
        if match:
            token = match.group(1).replace('-', '.')
            if legacy_chapter_key(token) == stored_key or token.upper() == stored_key.upper():
                tokens.append(normalize_chapter_key(token))
    if len(set(tokens)) > 1:
        raise ValueError('Eski bölüm kimliği için başlık ve URL kanıtları çelişiyor')
    return tokens[0] if tokens else normalize_chapter_key(stored_key)
