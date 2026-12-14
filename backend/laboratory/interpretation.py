"""Rich-text interpretive comments stored on a laboratory test for one centre."""
import re
from html import escape
from html.parser import HTMLParser

from laboratory.services import plain_range_text

_MAX_LENGTH = 20000
_BLOCK_TAGS = {'p', 'div', 'blockquote', 'h1', 'h2', 'h3', 'h4', 'li'}
_ALLOWED = _BLOCK_TAGS | {'br', 'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'sup', 'sub', 'ul', 'ol', 'span', 'font'}
_SKIP = {'script', 'style', 'iframe', 'object', 'embed', 'link', 'meta'}
_ALIGN = {'left', 'center', 'right', 'justify'}
_COLOR = re.compile(
    r'^(#[0-9a-fA-F]{3,8}|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\)|'
    r'rgba\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*(?:0|1|0?\.\d+)\s*\))$'
)
_FONT_SIZE = re.compile(r'^\d{1,2}(?:\.\d+)?(?:px|pt|em|%)$')


def interpretation_is_blank(value):
    return not plain_range_text(value)


def sanitize_interpretation(value):
    """Keep the formatting a result can print, and drop scripts and event handlers."""
    raw = value or ''
    if not raw.strip():
        return ''
    cleaner = _Sanitizer()
    cleaner.feed(raw)
    cleaner.close()
    html = ''.join(cleaner.parts)
    html = re.sub(r'(?:<br>\s*){3,}', '<br><br>', html)
    html = re.sub(r'^(?:<br>)+|(?:<br>)+$', '', html).strip()
    if interpretation_is_blank(html):
        return ''
    if len(html) > _MAX_LENGTH:
        from django.core.exceptions import ValidationError
        raise ValidationError('Interpretation is too long.')
    return html


def interpretation_html_for_result(result):
    """Return this centre's test interpretation, or '' when it should be omitted."""
    sample = getattr(result, 'sample', None)
    order = getattr(sample, 'order', None)
    if sample is None or order is None or not sample.centre_id or not order.test_id:
        return ''
    from laboratory.models import TestInterpretation
    body = (
        TestInterpretation.objects.filter(test_id=order.test_id, centre_id=sample.centre_id)
        .values_list('body', flat=True)
        .first()
    )
    if not body:
        return ''
    return sanitize_interpretation(body)


def to_reportlab_markup(value):
    """Turn stored interpretation HTML into the tags a ReportLab paragraph accepts."""
    html = sanitize_interpretation(value)
    if not html:
        return ''
    writer = _ReportLabMarkup()
    writer.feed(html)
    writer.close()
    markup = ''.join(writer.parts)
    markup = re.sub(r'(?:<br/>\s*){3,}', '<br/><br/>', markup).strip()
    return markup


def _safe_style(style):
    kept = []
    for chunk in (style or '').split(';'):
        if ':' not in chunk:
            continue
        key, raw_value = chunk.split(':', 1)
        key = key.strip().lower()
        value = raw_value.strip()
        if key == 'text-align' and value.lower() in _ALIGN:
            kept.append(f'text-align: {value.lower()}')
        elif key in ('color', 'background-color') and _COLOR.match(value):
            kept.append(f'{key}: {value}')
        elif key == 'font-size' and _FONT_SIZE.match(value):
            kept.append(f'font-size: {value}')
    return '; '.join(kept)


def _open_tag(tag, attrs):
    attr_html = ''
    if tag == 'font':
        allowed = {}
        for name, value in attrs:
            name = (name or '').lower()
            value = (value or '').strip()
            if name == 'color' and _COLOR.match(value):
                allowed['color'] = value
            elif name == 'size' and value in {'1', '2', '3', '4', '5', '6', '7'}:
                allowed['size'] = value
        if allowed:
            attr_html = ''.join(f' {key}="{escape(val, quote=True)}"' for key, val in allowed.items())
    else:
        style = ''
        for name, value in attrs:
            if (name or '').lower() == 'style':
                style = _safe_style(value)
                break
        if style:
            attr_html = f' style="{escape(style, quote=True)}"'
    return f'<{tag}{attr_html}>'


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _SKIP:
            self.skip += 1
            return
        if self.skip or tag not in _ALLOWED:
            return
        if tag == 'br':
            self.parts.append('<br>')
            return
        self.parts.append(_open_tag(tag, attrs))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _SKIP:
            if self.skip:
                self.skip -= 1
            return
        if self.skip or tag not in _ALLOWED or tag == 'br':
            return
        self.parts.append(f'</{tag}>')

    def handle_data(self, data):
        if self.skip or not data:
            return
        self.parts.append(escape(data))


class _ReportLabMarkup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.lists = []
        self.counts = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == 'br':
            self.parts.append('<br/>')
        elif tag in ('b', 'strong'):
            self.parts.append('<b>')
        elif tag in ('i', 'em'):
            self.parts.append('<i>')
        elif tag == 'u':
            self.parts.append('<u>')
        elif tag in ('s', 'strike'):
            self.parts.append('<strike>')
        elif tag == 'sup':
            self.parts.append('<super>')
        elif tag == 'sub':
            self.parts.append('<sub>')
        elif tag == 'font':
            color = ''
            for name, value in attrs:
                if (name or '').lower() == 'color' and _COLOR.match(value or ''):
                    color = value
            if color:
                self.parts.append(f'<font color="{escape(color, quote=True)}">')
            else:
                self.parts.append('<font>')
        elif tag in ('h1', 'h2', 'h3', 'h4'):
            self.parts.append('<b>')
        elif tag == 'ol':
            self.lists.append('ol')
            self.counts.append(0)
        elif tag == 'ul':
            self.lists.append('ul')
        elif tag == 'li':
            if self.lists and self.lists[-1] == 'ol':
                self.counts[-1] += 1
                self.parts.append(f'{self.counts[-1]}. ')
            else:
                self.parts.append('• ')

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ('b', 'strong'):
            self.parts.append('</b>')
        elif tag in ('h1', 'h2', 'h3', 'h4'):
            self.parts.append('</b><br/>')
        elif tag in ('i', 'em'):
            self.parts.append('</i>')
        elif tag == 'u':
            self.parts.append('</u>')
        elif tag in ('s', 'strike'):
            self.parts.append('</strike>')
        elif tag == 'sup':
            self.parts.append('</super>')
        elif tag == 'sub':
            self.parts.append('</sub>')
        elif tag == 'font':
            self.parts.append('</font>')
        elif tag in ('p', 'div', 'blockquote', 'li'):
            self.parts.append('<br/>')
        elif tag == 'ol' and self.lists:
            self.lists.pop()
            if self.counts:
                self.counts.pop()
        elif tag == 'ul' and self.lists:
            self.lists.pop()

    def handle_data(self, data):
        if data:
            self.parts.append(escape(data))
