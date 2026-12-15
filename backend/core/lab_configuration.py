"""Platform-admin setup for test parameters and result formats."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models.deletion import ProtectedError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect

from core.catalog import _audit, _checked, _decimal_or_none, _parse_choices, _text
from core.paging import PAGE_SIZES, paginate
from laboratory.models import (
    AnalyticalMethod, ParameterGender, ReferenceRange, ResultTemplate, ResultTemplateField,
    Test, TestParameter, UnitOfMeasure,
)
from laboratory.parameter_codes import allocate_parameter_code
from laboratory.services import sync_range_years
from laboratory.templates_svc import publish_template


def build_parameters_context(request):
    query = _text(request.GET, 'q')
    test_id = (request.GET.get('test') or '').strip()
    tests = list(Test.objects.filter(is_active=True).order_by('name'))
    selected_test = Test.objects.filter(pk=test_id).first() if test_id else None
    if selected_test and all(row.pk != selected_test.pk for row in tests):
        tests.insert(0, selected_test)
    rows = TestParameter.objects.filter(is_active=True).select_related('test', 'unit_of_measure', 'method').order_by(
        'test__name', 'display_order', 'name',
    )
    if selected_test:
        rows = rows.filter(test=selected_test)
    if query:
        rows = rows.filter(
            Q(code__icontains=query) | Q(name__icontains=query) | Q(test__name__icontains=query) | Q(test__code__icontains=query)
        )
    editing = None
    edit_id = (request.GET.get('parameter') or '').strip()
    if edit_id:
        editing = (
            TestParameter.objects.select_related('test', 'unit_of_measure', 'method')
            .prefetch_related('reference_ranges__gender')
            .filter(pk=edit_id)
            .first()
        )
        if editing and selected_test is None:
            selected_test = editing.test
    copy_from = None
    copy_id = (request.GET.get('copy') or '').strip()
    if copy_id and editing is None:
        copy_from = TestParameter.objects.select_related('test', 'method', 'unit_of_measure').filter(pk=copy_id).first()
    units = UnitOfMeasure.objects.filter(is_active=True).order_by('name')
    methods = AnalyticalMethod.objects.filter(is_active=True).order_by('name')
    genders = ParameterGender.objects.filter(is_active=True).order_by('sort_order', 'name')
    editing_ranges = []
    if editing:
        editing_ranges = list(
            editing.reference_ranges.filter(is_active=True).select_related('gender').order_by('sort_order', 'id')
        )
    return {
        'directory': paginate(request, rows, 'page'),
        'page_sizes': PAGE_SIZES,
        'query': query,
        'tests': tests,
        'test_finder': [
            {'id': test.pk, 'code': test.code, 'name': test.name}
            for test in tests
        ],
        'selected_test': selected_test,
        'editing': editing,
        'editing_ranges': editing_ranges,
        'copy_from': copy_from,
        'units': units,
        'all_units': UnitOfMeasure.objects.order_by('name'),
        'methods': methods,
        'all_methods': AnalyticalMethod.objects.order_by('name'),
        'genders': genders,
        'all_genders': ParameterGender.objects.order_by('sort_order', 'name'),
        'age_units': ReferenceRange.AGE_UNITS,
        'range_operators': ReferenceRange.OPERATORS,
        'result_types': TestParameter.RESULT_TYPES,
        'text_sizes': TestParameter.TEXT_SIZES,
        'result_positions': TestParameter.RESULT_POSITIONS,
        'preview_code': allocate_parameter_code(selected_test) if selected_test and editing is None else '',
        'copy_choices': TestParameter.objects.filter(is_active=True).select_related('test').order_by('test__code', 'name')[:400],
    }


def handle_parameters_post(request):
    action = request.POST.get('action')
    try:
        if action == 'save_unit':
            return _save_unit(request)
        if action == 'deactivate_unit':
            unit = get_object_or_404(UnitOfMeasure, pk=request.POST.get('unit'))
            unit.is_active = False
            unit.save(update_fields=['is_active', 'updated_at'])
            messages.success(request, f'{unit.symbol} is inactive.')
            return redirect('catalog-parameters')
        if action == 'save_method':
            return _save_method(request)
        if action == 'deactivate_method':
            method = get_object_or_404(AnalyticalMethod, pk=request.POST.get('method'))
            method.is_active = False
            method.save(update_fields=['is_active', 'updated_at'])
            messages.success(request, f'{method.name} is inactive.')
            return redirect('catalog-parameters')
        if action == 'save_gender':
            return _save_gender(request)
        if action == 'deactivate_gender':
            gender = get_object_or_404(ParameterGender, pk=request.POST.get('gender'))
            gender.is_active = False
            gender.save(update_fields=['is_active', 'updated_at'])
            messages.success(request, f'{gender.name} is inactive.')
            return redirect('catalog-parameters')
        if action == 'save_parameter':
            return _save_setup_parameter(request)
        if action == 'delete_parameter':
            param = get_object_or_404(TestParameter, pk=request.POST.get('parameter'))
            return _remove_parameter(request, param)
        if action == 'delete_range':
            row = get_object_or_404(ReferenceRange, pk=request.POST.get('range'))
            param = row.parameter
            row.delete()
            messages.success(request, 'Reference range removed.')
            return redirect(f'/catalog/parameters/?test={param.test_id}&parameter={param.pk}')
    except ValidationError as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', [str(exc)])))
        test = request.POST.get('test') or ''
        return redirect(f'/catalog/parameters/?test={test}' if test else 'catalog-parameters')
    messages.error(request, 'Choose a parameter action.')
    return redirect('catalog-parameters')


def _remove_parameter(request, param):
    """Drop a parameter from the test. Keep the row when a result already used it."""
    test_pk = param.test_id
    code = param.code
    param.template_fields.all().delete()
    try:
        param.delete()
    except ProtectedError:
        param.is_active = False
        param.show_in_report = False
        param.is_required = False
        retired = f'{code[:28]}~{param.pk}'[:40]
        if not TestParameter.objects.filter(test_id=test_pk, code=retired).exclude(pk=param.pk).exists():
            param.code = retired
        param.save(update_fields=['is_active', 'show_in_report', 'is_required', 'code', 'updated_at'])
        messages.success(
            request,
            f'{code} was removed from this test. Results that already used it keep the recorded value.',
        )
    else:
        messages.success(request, f'Parameter {code} was removed.')
    return redirect(f'/catalog/parameters/?test={test_pk}')


def _save_unit(request):
    symbol = _text(request.POST, 'symbol')
    name = _text(request.POST, 'name') or symbol
    if not symbol:
        raise ValidationError('Enter the unit symbol, for example g/dL.')
    code = _text(request.POST, 'unit_code').upper() or ''.join(ch for ch in symbol.upper() if ch.isalnum())[:20]
    if not code:
        raise ValidationError('Enter a short code for this unit.')
    if UnitOfMeasure.objects.filter(code__iexact=code).exists():
        raise ValidationError(f'Unit code {code} already exists.')
    if UnitOfMeasure.objects.filter(symbol__iexact=symbol).exists():
        raise ValidationError(f'{symbol} is already on the unit list.')
    unit = UnitOfMeasure.objects.create(code=code, name=name, symbol=symbol, is_active=True)
    _audit(request, 'UNIT_CREATED', unit, {'code': unit.code, 'symbol': unit.symbol})
    messages.success(request, f'Unit {unit.symbol} was added.')
    return redirect('catalog-parameters')


def _save_method(request):
    name = _text(request.POST, 'method_label')
    if not name:
        raise ValidationError('Enter the analytical method name, for example Spectrophotometry.')
    code = _text(request.POST, 'method_code').upper() or ''.join(ch for ch in name.upper() if ch.isalnum())[:20]
    if not code:
        raise ValidationError('Enter a short code for this method.')
    if AnalyticalMethod.objects.filter(code__iexact=code).exists():
        raise ValidationError(f'Method code {code} already exists.')
    if AnalyticalMethod.objects.filter(name__iexact=name).exists():
        raise ValidationError(f'{name} is already on the method list.')
    method = AnalyticalMethod.objects.create(code=code, name=name[:120], is_active=True)
    _audit(request, 'ANALYTICAL_METHOD_CREATED', method, {'code': method.code, 'name': method.name})
    messages.success(request, f'Method {method.name} was added.')
    return redirect('catalog-parameters')


def _save_gender(request):
    name = _text(request.POST, 'gender_name')
    if not name:
        raise ValidationError('Enter a gender option name, for example Male or Female.')
    code = _text(request.POST, 'gender_code').upper() or ''.join(ch for ch in name.upper() if ch.isalnum())[:20]
    if not code:
        raise ValidationError('Enter a short code for this gender option.')
    match_sex = _text(request.POST, 'match_sex').upper()[:1]
    if match_sex not in ('', 'M', 'F'):
        raise ValidationError('Match sex must be blank, M, or F.')
    if ParameterGender.objects.filter(code__iexact=code).exists():
        raise ValidationError(f'Gender code {code} already exists.')
    try:
        sort_order = int(request.POST.get('gender_sort') or 100)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Sort order must be a whole number.') from exc
    gender = ParameterGender.objects.create(
        code=code, name=name[:40], match_sex=match_sex, sort_order=sort_order, is_active=True,
    )
    _audit(request, 'PARAMETER_GENDER_CREATED', gender, {'code': gender.code, 'name': gender.name})
    messages.success(request, f'Gender option {gender.name} was added.')
    return redirect('catalog-parameters')


def _save_setup_parameter(request):
    test = get_object_or_404(Test, pk=request.POST.get('test'))
    name = _text(request.POST, 'param_name')
    if not name:
        raise ValidationError('Parameter display name is required.')
    result_type = _text(request.POST, 'result_type') or 'NUMBER'
    if result_type not in dict(TestParameter.RESULT_TYPES):
        raise ValidationError('Choose a result format type.')
    unit = None
    unit_symbol = ''
    if request.POST.get('unit_of_measure'):
        unit = UnitOfMeasure.objects.filter(pk=request.POST.get('unit_of_measure'), is_active=True).first()
        if unit is None:
            raise ValidationError('Choose a unit of measurement from the list.')
        unit_symbol = unit.symbol if unit.symbol != '—' else ''
    method = None
    method_name = ''
    if request.POST.get('method'):
        method = AnalyticalMethod.objects.filter(pk=request.POST.get('method'), is_active=True).first()
        if method is None:
            raise ValidationError('Choose a method from the list, or add one first.')
        method_name = method.name
    text_size = _text(request.POST, 'text_size') or 'SAME'
    if text_size not in dict(TestParameter.TEXT_SIZES):
        text_size = 'SAME'
    position = _text(request.POST, 'result_position') or 'BENEATH'
    if position not in dict(TestParameter.RESULT_POSITIONS):
        position = 'BENEATH'
    dec_raw = _text(request.POST, 'decimal_places')
    try:
        decimal_places = int(dec_raw) if dec_raw != '' else None
    except ValueError as exc:
        raise ValidationError('Number of decimals must be a whole number.') from exc
    try:
        display_order = int(request.POST.get('display_order') or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError('Sequence must be a whole number.') from exc
    choices = _parse_choices(request.POST.get('choices'))
    param_id = (request.POST.get('parameter') or '').strip()
    fields = dict(
        name=name,
        result_type=result_type,
        unit_of_measure=unit,
        unit=unit_symbol,
        text_size=text_size,
        result_position=position,
        note=_text(request.POST, 'note'),
        barcode_suffix=_text(request.POST, 'barcode_suffix'),
        method=method,
        method_name=method_name,
        decimal_places=decimal_places,
        display_order=display_order,
        choices=choices,
        calculation=_text(request.POST, 'calculation'),
        section_code=_text(request.POST, 'section_code').upper(),
        uses_normal_ranges=_checked(request.POST, 'uses_normal_ranges'),
        show_in_report=_checked(request.POST, 'show_in_report'),
        parameter_in_bold=_checked(request.POST, 'parameter_in_bold'),
        is_required=_checked(request.POST, 'is_required'),
        require_comment_if_abnormal=_checked(request.POST, 'require_comment_if_abnormal'),
        critical_comment_required=_checked(request.POST, 'critical_comment_required'),
    )
    if param_id:
        param = get_object_or_404(TestParameter, pk=param_id, test=test)
        for key, value in fields.items():
            setattr(param, key, value)
        param.save()
        action = 'TEST_PARAMETER_UPDATED'
    else:
        param = TestParameter.objects.create(
            test=test, code=allocate_parameter_code(test), **fields,
        )
        action = 'TEST_PARAMETER_CREATED'
    if param.uses_normal_ranges:
        _save_normal_ranges(request, param)
    _audit(request, action, param, {
        'test': test.code, 'parameter': param.code, 'name': param.name,
        'uses_normal_ranges': param.uses_normal_ranges,
    })
    messages.success(request, f'Parameter {param.code} — {param.name} was saved. Use this code for analyser mapping.')
    return redirect(f'/catalog/parameters/?test={test.pk}&parameter={param.pk}')


def _save_normal_ranges(request, param):
    """Replace active normal-range rows from the multi-row enterprise grid."""
    genders = request.POST.getlist('range_gender')
    if not genders and not request.POST.getlist('range_display') and not request.POST.getlist('range_id'):
        return
    count = max(
        len(genders),
        len(request.POST.getlist('range_display')),
        len(request.POST.getlist('range_low')),
        len(request.POST.getlist('range_id')),
        len(request.POST.getlist('range_critical_value')),
        len(request.POST.getlist('range_unit')),
    )
    keep_ids = []
    for index in range(count):
        gender_id = (genders[index] if index < len(genders) else '').strip()
        display = _list_item(request.POST.getlist('range_display'), index)
        low = _decimal_or_none(_list_item(request.POST.getlist('range_low'), index), 'Low range')
        high = _decimal_or_none(_list_item(request.POST.getlist('range_high'), index), 'High range')
        critical_low = _decimal_or_none(_list_item(request.POST.getlist('range_critical_low'), index), 'C.V Min')
        critical_high = _decimal_or_none(_list_item(request.POST.getlist('range_critical_high'), index), 'C.V Max')
        approval_low = _decimal_or_none(_list_item(request.POST.getlist('range_approval_low'), index), 'A.V Min')
        approval_high = _decimal_or_none(_list_item(request.POST.getlist('range_approval_high'), index), 'A.V Max')
        verify_low = _decimal_or_none(_list_item(request.POST.getlist('range_verify_low'), index), 'Ver Min')
        verify_high = _decimal_or_none(_list_item(request.POST.getlist('range_verify_high'), index), 'Ver Max')
        pan_low = _decimal_or_none(_list_item(request.POST.getlist('range_pan_low'), index), 'Min_Min')
        pan_high = _decimal_or_none(_list_item(request.POST.getlist('range_pan_high'), index), 'Max_Max')
        app_low = _decimal_or_none(_list_item(request.POST.getlist('range_app_low'), index), 'App Min')
        app_high = _decimal_or_none(_list_item(request.POST.getlist('range_app_high'), index), 'App Max')
        age_min = _decimal_or_none(_list_item(request.POST.getlist('range_age_min'), index), 'Min age')
        age_max = _decimal_or_none(_list_item(request.POST.getlist('range_age_max'), index), 'Max age')
        age_min_unit = (_list_item(request.POST.getlist('range_age_min_unit'), index) or 'YEARS').upper()
        age_max_unit = (_list_item(request.POST.getlist('range_age_max_unit'), index) or 'YEARS').upper()
        operator = _range_operator(_list_item(request.POST.getlist('range_operator'), index))
        abnormal_operator = _range_operator(_list_item(request.POST.getlist('range_abnormal_operator'), index))
        critical_operator = _range_operator(_list_item(request.POST.getlist('range_critical_operator'), index))
        approval_operator = _range_operator(_list_item(request.POST.getlist('range_approval_operator'), index))
        critical_value_text = _list_item(request.POST.getlist('range_critical_value'), index)
        approval_value_text = _list_item(request.POST.getlist('range_approval_value'), index)
        verify_range_text = _list_item(request.POST.getlist('range_verify_range'), index)
        pan_range_text = _list_item(request.POST.getlist('range_pan_range'), index)
        app_flags = _list_item(request.POST.getlist('range_app_flags'), index)
        unit = _list_item(request.POST.getlist('range_unit'), index)
        population = _list_item(request.POST.getlist('range_population'), index)
        range_id = (_list_item(request.POST.getlist('range_id'), index) or '').strip()
        if age_min_unit not in dict(ReferenceRange.AGE_UNITS):
            age_min_unit = 'YEARS'
        if age_max_unit not in dict(ReferenceRange.AGE_UNITS):
            age_max_unit = 'YEARS'
        empty = (
            not gender_id and not display and low is None and high is None
            and critical_low is None and critical_high is None
            and approval_low is None and approval_high is None
            and verify_low is None and verify_high is None
            and pan_low is None and pan_high is None
            and app_low is None and app_high is None
            and age_min is None and age_max is None
            and not population and not critical_value_text and not approval_value_text
            and not verify_range_text and not pan_range_text and not app_flags and not unit
            and not operator and not abnormal_operator and not critical_operator and not approval_operator
        )
        if empty:
            continue
        gender = None
        sex = ''
        if gender_id:
            gender = ParameterGender.objects.filter(pk=gender_id, is_active=True).first()
            if gender is None:
                raise ValidationError('Choose a gender from the list for each normal-range row.')
            sex = gender.match_sex or ''
        payload = dict(
            parameter=param,
            gender=gender,
            sex=sex,
            population_label=population,
            age_min_amount=age_min,
            age_min_unit=age_min_unit,
            age_max_amount=age_max,
            age_max_unit=age_max_unit,
            operator=operator,
            low=low,
            high=high,
            abnormal_operator=abnormal_operator,
            critical_operator=critical_operator,
            approval_operator=approval_operator,
            critical_low=critical_low,
            critical_high=critical_high,
            critical_value_text=critical_value_text,
            approval_low=approval_low,
            approval_high=approval_high,
            approval_value_text=approval_value_text,
            verify_low=verify_low,
            verify_high=verify_high,
            verify_range_text=verify_range_text,
            pan_low=pan_low,
            pan_high=pan_high,
            pan_range_text=pan_range_text,
            app_low=app_low,
            app_high=app_high,
            app_flags=app_flags,
            unit=unit,
            display_text=display,
            sort_order=len(keep_ids),
            version=1,
            is_active=True,
        )
        row = None
        if range_id:
            row = ReferenceRange.objects.filter(pk=range_id, parameter=param).first()
        if row is None:
            row = ReferenceRange(parameter=param)
        for key, value in payload.items():
            setattr(row, key, value)
        sync_range_years(row)
        row.save()
        keep_ids.append(row.pk)
    param.reference_ranges.exclude(pk__in=keep_ids).update(is_active=False)


def _range_operator(value):
    if value not in dict(ReferenceRange.OPERATORS):
        return ''
    return value


def _list_item(values, index):
    if index < len(values):
        return (values[index] or '').strip()
    return ''


def build_formats_context(request):
    query = _text(request.GET, 'q')
    test_id = (request.GET.get('test') or '').strip()
    selected_test = Test.objects.select_related('service_group', 'specimen_type', 'default_template').filter(pk=test_id).first() if test_id else None
    rows = ResultTemplate.objects.select_related('test', 'test__service_group').annotate(field_count=Count('fields')).order_by('test__name', '-version')
    if query:
        rows = rows.filter(Q(format_code__icontains=query) | Q(name__icontains=query) | Q(test__name__icontains=query) | Q(test__code__icontains=query))
    template = None
    template_id = (request.GET.get('format') or '').strip()
    if template_id:
        template = ResultTemplate.objects.select_related('test').filter(pk=template_id).first()
        if template and selected_test is None:
            selected_test = template.test
    if template is None and selected_test:
        current = selected_test.default_template if selected_test.default_template_id else None
        if current and current.is_active and current.status != 'RETIRED':
            template = current
        else:
            template = (
                ResultTemplate.objects.filter(test=selected_test, status='PUBLISHED', is_active=True)
                .order_by('-version')
                .first()
            ) or current
    fields = []
    available = TestParameter.objects.none()
    if template:
        fields = list(template.fields.select_related('parameter').order_by('display_order', 'parameter__name'))
    if selected_test:
        used = {row.parameter_id for row in fields}
        available = selected_test.parameters.exclude(pk__in=used).order_by('display_order', 'name')
    return {
        'directory': paginate(request, rows, 'page'),
        'page_sizes': PAGE_SIZES,
        'query': query,
        'tests': Test.objects.filter(is_active=True).select_related('service_group').order_by('name'),
        'selected_test': selected_test,
        'template': template,
        'fields': fields,
        'available_parameters': available,
        'unmapped_tests': Test.objects.filter(is_active=True, default_template__isnull=True).count(),
    }


def handle_formats_post(request):
    action = request.POST.get('action')
    try:
        if action == 'save_format':
            return _save_format(request)
        if action == 'remove_field':
            field = get_object_or_404(ResultTemplateField, pk=request.POST.get('field'))
            template = field.template
            field.delete()
            messages.success(request, 'Parameter removed from this format.')
            return redirect(f'/catalog/formats/?test={template.test_id}&format={template.pk}')
    except ValidationError as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', [str(exc)])))
        test = request.POST.get('test') or ''
        return redirect(f'/catalog/formats/?test={test}' if test else 'catalog-formats')
    messages.error(request, 'Choose a format action.')
    return redirect('catalog-formats')


def _save_format(request):
    test = get_object_or_404(Test, pk=request.POST.get('test'))
    template_id = (request.POST.get('format') or '').strip()
    template = ResultTemplate.objects.filter(pk=template_id, test=test).first() if template_id else None
    if template is None and test.default_template_id:
        template = test.default_template
    report_title = _text(request.POST, 'report_title') or test.name
    captions = {
        'report_title': report_title,
        'column_caption_1': _text(request.POST, 'column_caption_1') or 'Test',
        'column_caption_2': _text(request.POST, 'column_caption_2') or 'Result',
        'column_caption_3': _text(request.POST, 'column_caption_3') or 'Units',
        'column_caption_4': _text(request.POST, 'column_caption_4') or 'Biological Reference Interval',
        'interpretation': _text(request.POST, 'interpretation'),
        'report_header': _text(request.POST, 'report_header'),
        'report_footer': _text(request.POST, 'report_footer'),
        'is_default_male': _checked(request.POST, 'is_default_male'),
        'is_default_female': _checked(request.POST, 'is_default_female'),
    }
    if template is None:
        template = ResultTemplate.objects.create(
            test=test, name='Standard', version=1, status='DRAFT', instructions=_text(request.POST, 'interpretation'),
            **captions,
        )
    else:
        for key, value in captions.items():
            setattr(template, key, value)
        template.instructions = captions['interpretation']
        template.save()
    add_id = (request.POST.get('add_parameter') or '').strip()
    if add_id:
        parameter = get_object_or_404(TestParameter, pk=add_id, test=test)
        if not template.fields.filter(parameter=parameter).exists():
            ResultTemplateField.objects.create(
                template=template, parameter=parameter,
                display_order=int(request.POST.get('add_sequence') or (template.fields.count() + 1)),
                section_label=_text(request.POST, 'add_subtitle'),
                is_gross=_checked(request.POST, 'add_gross'),
                show_reference_range=True,
                include_in_report=parameter.show_in_report,
            )
    for field in template.fields.all():
        key = str(field.pk)
        if request.POST.get(f'remove-{key}'):
            field.delete()
            continue
        seq = request.POST.get(f'sequence-{key}')
        if seq is not None and str(seq).strip() != '':
            try:
                field.display_order = int(seq)
            except ValueError as exc:
                raise ValidationError('Sequence must be a whole number.') from exc
        field.section_label = _text(request.POST, f'subtitle-{key}')
        field.is_gross = _checked(request.POST, f'gross-{key}')
        field.include_in_report = field.parameter.show_in_report
        field.save()
    publish_template(template, request.user)
    test.default_template = template
    test.save(update_fields=['default_template', 'updated_at'])
    _audit(request, 'TEST_FORMAT_SAVED', template, {'test': test.code, 'format': template.format_code})
    messages.success(request, f'Format {template.format_code} is mapped to {test.code}.')
    return redirect(f'/catalog/formats/?test={test.pk}&format={template.pk}')
