"""Observed creation-setting constraints, not a complete REGULAR acceptance contract.

Evidence: official OPTIONS /simulations, actions.POST.settings.children,
observed 2026-12-26; cross-checked with the Simulation Settings tutorial.
Keep unknown defaults and response-only metadata distinct from request settings.
"""
import re


DEFAULT_SIMULATION_MODE = 'FULL'
MODES = ('FULL', 'QUICK')
TOGGLES = ('OFF', 'ON')


def validate_present_request_settings(settings: dict) -> None:
    """Check the newly verified constraints on explicitly supplied request keys.

    The regular compiler separately requires all its base settings, including
    visualization. Legacy partial payload construction remains unchanged. A
    canonical year/month/day testPeriod string in the observed range only
    passes a necessary local check: not every interior duration or REGULAR
    applicability has been verified.
    """
    if type(settings) is not dict:
        raise ValueError('simulation settings must be an object')
    for name in ('maxTrade', 'maxPosition', 'simulationMode'):
        allowed = MODES if name == 'simulationMode' else TOGGLES
        if name in settings and (type(settings[name]) is not str or settings[name] not in allowed):
            raise ValueError('settings.' + name + ' must be one of ' + ', '.join(allowed))
    if 'visualization' in settings and type(settings['visualization']) is not bool:
        raise ValueError('settings.visualization must be a boolean')
    if 'testPeriod' in settings:
        value = settings['testPeriod']
        match = (re.fullmatch(r'P([0-6])Y(0|[1-9]|1[01])M(0|[1-9]|[12][0-9]|3[01])D', value)
                 if type(value) is str else None)
        if not match or (match[1] == '6' and (match[2], match[3]) != ('0', '0')):
            raise ValueError('settings.testPeriod is outside the locally verified P0Y0M0D to P6Y0M0D form/range')
    for name in ('startDate', 'endDate'):
        if name in settings:
            raise ValueError('settings.' + name + ' is not in the observed creation contract; '
                             'reconcile response metadata with the original request first')


def reported_mode_conflicts(requested: dict, reported: dict) -> bool:
    """Only an explicitly reported contrary/invalid mode contradicts the request.

    Absent response metadata is not proof of a mode. Missing request mode has
    the observed explicit FULL default. This does not rewrite either identity.
    """
    mode = requested.get('simulationMode', DEFAULT_SIMULATION_MODE)
    return (type(mode) is not str or mode not in MODES
            or ('simulationMode' in reported and
                (type(reported['simulationMode']) is not str or reported['simulationMode'] != mode)))
