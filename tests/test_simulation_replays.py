"""Published replay evidence must agree with the exercised fixture outcomes."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / 'docs/simulations/v5'


def test_all_situations_have_complete_scaled_terminal_artifacts():
    data = json.loads((BUNDLE / 'replays.json').read_text())
    assert {s['id'] for s in data['scenarios']} == {'B01','B04','B06','B15','C01','C02','C05','C16','D01','D02','D03','D04'}
    for scenario in data['scenarios']:
        assert scenario['commands'] and scenario['inputs']
        for frame in scenario['frames']:
            root = ET.parse(BUNDLE / frame['image']).getroot()
            assert root.attrib['viewBox'] == '0 0 1512 874'
            assert root.find('.//{http://www.w3.org/2000/svg}clipPath') is None
            assert frame['command'].startswith('erawan ')
            assert '/home/' not in frame['text']


def test_reviewed_outcomes_and_resume_evidence():
    scenarios = {s['id']:s for s in json.loads((BUNDLE / 'replays.json').read_text())['scenarios']}
    for sid in ('D01','D02'):
        assert '0 linked' in scenarios[sid]['frames'][-1]['text']
        assert '0 refused' in scenarios[sid]['frames'][-1]['text']
    assert '1 linked' in scenarios['D04']['frames'][-1]['text']
    assert 'no group in this report is marked' in scenarios['D03']['frames'][-1]['text']
    assert any('proposal-client-b.pdf' in f['text'] for f in scenarios['C16']['frames'])
    assert any(f['gate'] and f['event']=='y' for f in scenarios['C16']['frames'])
    start, resume = scenarios['B15']['frames'][:2]
    assert '1/3' in start['text'] and '1/3' in resume['text']
    assert '40.0 MiB/240.0 MiB' in start['text'] and '40.0 MiB/240.0 MiB' in resume['text']
    for s in scenarios.values():
        if s['family']=='backup':
            assert 'simulated job data' in s['capture']
            assert 'backup complete and verified' in s['frames'][-1]['text']
