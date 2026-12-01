"""Tests for tools/ks_rules.py (NIN-28): rule matching, the unit check, group headers. Run: python tests/test_ks_rules.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))
sys.stdout.reconfigure(encoding='utf-8')
import ks_rules as K  # noqa: E402


def test_rules_by_text():
    assert K.rule_for('Полагане на силиконова мазилка по фасадни стени', 'м²')[0] == 'revit:facade_net_area'
    assert K.rule_for('Полагане на паропропусклива хидроизолация по покрив', 'м²')[0] == 'revit:roof_area'
    assert K.rule_for('Демонтаж на дървена вътрешна обшивка по покрив (60%)', 'м²')[0] == 'percent:60:revit:roof_area'
    assert K.rule_for('Доставка и монтаж на шапки на коминни тела', 'бр.')[0] == 'revit:chimney_count'
    assert K.rule_for('Товарене и извозване на отпадъци', 'м³')[0] == 'manual'


def test_unit_check_keeps_area_rules_off_counts_and_volumes():
    assert K.rule_for('Монтаж на нови табакери с ламаринена обшивка на покрив', 'бр.')[0] == 'manual'
    assert K.rule_for('Подмяна на компрометирани елементи на дървена носеща конструкция (20%)', 'м³')[0] == 'manual'
    rule, what = K.rule_for('Демонтаж на покривни керемиди', 'бр.')
    assert rule == 'manual' and 'бр.' in what


def test_group_headers():
    assert K.is_group('ЕСМ №1 - Топлоизолиране на външни стени') and K.is_group('Mонтажни работи')
    assert not K.is_group('Монтаж на нови корнизи')


if __name__ == '__main__':
    for n, f in list(globals().items()):
        if n.startswith('test_'):
            f()
            print('ok', n)
