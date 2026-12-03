"""Bounded per-browser research evidence; no paths or global run registry."""
from collections import OrderedDict
import base64
import hashlib
from typing import Any
from .comparison import compare_results
from .evidence import build_bundle
from .experiment import ResultCollector
from .research_models import ExperimentResult, ResearchError, canonical_json


class ResearchState:
    def __init__(self):
        self.results: OrderedDict[str, ExperimentResult] = OrderedDict()
        self.collector: ResultCollector | None = None
        self.comparison: dict[str, Any] | None = None
        self.evicted = 0
        self.error: str | None = None

    def attach(self, campaign, config):
        self.collector = ResultCollector(campaign, config=config)
        self.error = None

    def record(self, event):
        if self.collector is not None:
            self.collector.add(event)

    def archive(self, status, diagnostics):
        if self.collector is None or status.source is None:
            return
        try:
            result = self.collector.finish(status, diagnostics=diagnostics, cleanup_complete=True)
            self.results[result.result_id] = result
            if len(self.results) > 4:
                self.results.popitem(last=False)
                self.evicted += 1
            if self.comparison is not None and any(self.comparison[name] not in self.results for name in ('left_result_id','right_result_id')):
                self.comparison = None
            self.error = None
        except ResearchError as error:
            self.error = error.code
        finally:
            self.collector = None

    def summary(self):
        values = []
        for result in self.results.values():
            data = result.to_dict()
            config = data['configuration']
            values.append(dict(result_id=result.result_id, experiment_id=result.experiment_id,
                kind=data['kind'], complete=data['execution']['complete'],
                model=config['parameters'].get('model') if config else None,
                logical_sha256=result.logical_sha256, delivered=data['output_counts']['delivered'],
                observed=data['output']['observed']))
        return dict(results=values, comparison=self.comparison, evicted=self.evicted, error=self.error,
                    limits=dict(results=4, artifact_bytes=40960))

    def action(self, action, arguments):
        if action == 'compare':
            if set(arguments) != {'left_id','right_id'}:
                raise ResearchError('invalid_comparison_arguments')
            ids = [arguments['left_id'],arguments['right_id']]
        elif action == 'export_result':
            if set(arguments) != {'result_ids','format'} or type(arguments['result_ids']) is not list or not 1 <= len(arguments['result_ids']) <= 2:
                raise ResearchError('invalid_export_arguments')
            ids = arguments['result_ids']
            if type(arguments['format']) is not str or arguments['format'] not in ('json','bundle'):
                raise ResearchError('unsupported_export_format')
        else:
            raise ResearchError('unknown_action')
        if any(type(identifier) is not str or identifier not in self.results for identifier in ids):
            raise ResearchError('stale_result')
        results = [self.results[identifier] for identifier in ids]
        if action == 'compare':
            self.comparison = compare_results(results[0],results[1])
            return dict(comparison=self.comparison)
        comparison = compare_results(results[0],results[1]) if len(results) == 2 else None
        if arguments['format'] == 'bundle':
            raw = build_bundle(results,comparison=comparison)
            filename = 'pulsebridge-evidence.json'
        else:
            raw = canonical_json(dict(format='pulsebridge.results',schema_version=1,
                                      results=[result.to_dict() for result in results], comparison=comparison))
            filename = 'pulsebridge-result.json'
        if len(raw) > 40960:
            raise ResearchError('artifact_byte_limit')
        return dict(artifact=dict(filename=filename,mime_type='application/json',encoding='base64',
                                  sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),
                                  content=base64.b64encode(raw).decode('ascii')))
