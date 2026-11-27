import React, { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { ArtworkImage } from './ArtworkImage';
import { Icon } from './Icon';
import { RailTitle } from './RailTitle';

const POSTER = { width: 60, height: 90 };

// Opening a journal link goes through the same `onOpenLink(href, item, row)`
// contract as shelf cards; the item carries a card with that href so the
// native adapter can route it like any card.
function linkItem(entry, href) {
  return { card: { href, title: entry.title } };
}

function joined(parts) {
  return parts.filter(Boolean).join(' • ');
}

function Poster({ entry, palette, onOpen }) {
  return <Pressable accessibilityRole="link" accessibilityLabel={entry.title} disabled={!entry.href}
    onPress={onOpen} style={[styles.poster, { backgroundColor: palette.surfaceStrong }]}>
    <ArtworkImage src={entry.image} title={entry.title} style={styles.posterImage}
      palette={{ placeholder: palette.surfaceStrong, textMuted: palette.textMuted }} />
  </Pressable>;
}

function MediaTypeChip({ mediaType, palette }) {
  if (!mediaType) return null;
  return <View style={[styles.chip, { backgroundColor: palette.surfaceStrong }]}>
    <Text style={[styles.chipText, { color: palette.textSecondary }]}>{mediaType.toUpperCase()}</Text>
  </View>;
}

function EntryTitle({ entry, palette, onOpen }) {
  return <Pressable accessibilityRole="link" disabled={!entry.href} onPress={onOpen}>
    <Text numberOfLines={1} style={[styles.title, { color: palette.text }]}>{entry.title}</Text>
  </Pressable>;
}

function SingleEntry({ entry, labels, palette, open }) {
  const onOpen = entry.href ? () => open(entry.href, entry) : undefined;
  const meta = joined([
    entry.time,
    entry.runtimeMinutes ? `${entry.runtimeMinutes} ${labels.minutes}` : '',
    entry.rewatchCount ? `${labels.rewatch} ${entry.rewatchCount}` : '',
  ]);
  return <View style={[styles.card, styles.cardRow, { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <Poster entry={entry} palette={palette} onOpen={onOpen} />
    <View style={styles.body}>
      <MediaTypeChip mediaType={entry.mediaType} palette={palette} />
      <EntryTitle entry={entry} palette={palette} onOpen={onOpen} />
      {entry.episodeCode ? <Text numberOfLines={1} style={styles.small}>
        <Text style={[styles.code, { color: palette.accent }]}>{entry.episodeCode}</Text>
        {entry.episodeTitle ? <Text style={{ color: palette.textMuted }}>{` · ${entry.episodeTitle}`}</Text> : null}
      </Text> : entry.author ? <Text numberOfLines={1} style={[styles.small, { color: palette.textMuted }]}>{entry.author}</Text> : null}
      {meta ? <Text style={[styles.small, { color: palette.textMuted }]}>{meta}</Text> : null}
    </View>
    {entry.score || entry.publicScore ? <View style={styles.score}>
      {entry.score ? <Text style={styles.star}>{`★ ${entry.score}`}</Text> : null}
      {entry.publicScore ? <Text style={[styles.small, { color: palette.textMuted }]}>{`(${entry.publicScore})`}</Text> : null}
    </View> : null}
  </View>;
}

function BingeGroup({ group, labels, palette, open }) {
  const [expanded, setExpanded] = useState(false);
  const onOpen = group.href ? () => open(group.href, group) : undefined;
  const meta = joined([
    group.time,
    group.runtimeMinutes ? `${group.runtimeMinutes} ${labels.minutes}` : '',
    `${group.count} ${labels.episodes}`,
  ]);
  const toggle = () => setExpanded(current => !current);
  return <View style={[styles.card, { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <Pressable onPress={toggle} style={styles.cardRow}>
      <Poster entry={group} palette={palette} onOpen={onOpen} />
      <View style={styles.body}>
        <MediaTypeChip mediaType={group.mediaType} palette={palette} />
        <EntryTitle entry={group} palette={palette} onOpen={onOpen} />
        {group.episodeRange ? <Text style={[styles.small, styles.code, { color: palette.accent }]}>{group.episodeRange}</Text> : null}
        <Text style={[styles.small, { color: palette.textMuted }]}>{meta}</Text>
      </View>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded }}
        accessibilityLabel={`${labels.toggleEpisodes} ${group.title}`} onPress={toggle} style={styles.toggle}>
        <View style={expanded ? styles.flipped : null}>
          <Icon spec={actionIcons.chevronDown} color={palette.textMuted} size={16} />
        </View>
      </Pressable>
    </Pressable>
    {expanded ? <View style={[styles.episodes, { borderTopColor: palette.border }]}>
      {(group.episodes || []).map(episode => <View key={episode.key} style={styles.episode}>
        <View style={styles.episodeTitle}>
          {episode.episodeCode ? <Text style={[styles.small, styles.code, { color: palette.accent }]}>{episode.episodeCode}</Text> : null}
          <Pressable accessibilityRole="link" disabled={!episode.href} style={styles.shrink}
            onPress={episode.href ? () => open(episode.href, episode) : undefined}>
            <Text numberOfLines={1} style={[styles.small, { color: palette.text }]}>{episode.title}</Text>
          </Pressable>
        </View>
        <Text style={[styles.small, { color: palette.textMuted }]}>
          {joined([episode.time, episode.runtimeMinutes ? `${episode.runtimeMinutes}m` : ''])}
          {episode.score ? <Text style={styles.star}>{`  ★ ${episode.score}`}</Text> : null}
        </Text>
      </View>)}
    </View> : null}
  </View>;
}

/** The Home Activity Journal: recent days of history as a vertical list, with
 * consecutive episodes of one show folded into a collapsible binge card. The
 * server row (`kind: 'journal'`) carries every display string.
 */
export function HomeJournal({ row, palette, onOpenLink, onOpenRowTitle }) {
  const journal = row.journal || {};
  const labels = journal.labels || {};
  const open = (href, entry) => onOpenLink?.(href, linkItem(entry, href), row);
  const title = row.titleMain || row.title;
  return <View style={styles.root}>
    <View style={styles.header}>
      <View style={styles.headerText}>
        {row.url && onOpenRowTitle
          ? <Pressable accessibilityRole="link" onPress={() => onOpenRowTitle(row.url, row)}>
            <RailTitle color={palette.text}>{title}</RailTitle>
          </Pressable>
          : <RailTitle color={palette.text}>{title}</RailTitle>}
        {row.summary ? <Text style={[styles.small, { color: palette.textMuted }]}>{row.summary}</Text> : null}
      </View>
      {journal.historyUrl ? <Pressable accessibilityRole="link" style={styles.viewAll}
        onPress={() => onOpenLink?.(journal.historyUrl, linkItem({ title: labels.viewHistory }, journal.historyUrl), row)}>
        <Text style={[styles.viewAllText, { color: palette.accent }]}>{labels.viewHistory}</Text>
        <Icon spec={actionIcons.chevronRight} color={palette.accent} size={14} />
      </Pressable> : null}
    </View>
    {(journal.days || []).map(day => <View key={day.key} style={styles.day}>
      <View style={[styles.dayHeader, { borderBottomColor: palette.surfaceStrong }]}>
        <Text style={styles.dayDate}>
          <Text style={[styles.weekday, { color: palette.accent }]}>{day.weekday}</Text>
          <Text style={[styles.small, { color: palette.textMuted }]}>{`  • ${day.dateLabel}`}</Text>
        </Text>
        {day.runtimeLabel ? <Text style={[styles.small, styles.strong, { color: palette.textMuted }]}>{day.runtimeLabel}</Text> : null}
      </View>
      <View style={styles.list}>
        {(day.items || []).map(item => (item.isGroup
          ? <BingeGroup key={item.key} group={item} labels={labels} palette={palette} open={open} />
          : <SingleEntry key={item.key} entry={item} labels={labels} palette={palette} open={open} />))}
      </View>
    </View>)}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 16 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  headerText: { flex: 1, minWidth: 0, gap: 2 },
  viewAll: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  viewAllText: { fontSize: 12, fontWeight: '500' },
  day: { gap: 10 },
  dayHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', borderBottomWidth: 1, paddingBottom: 6 },
  dayDate: { flexShrink: 1 },
  weekday: { fontSize: 14, fontWeight: '700' },
  list: { gap: 10 },
  card: { borderWidth: 1, borderRadius: 8, overflow: 'hidden' },
  cardRow: { flexDirection: 'row', alignItems: 'center', gap: 14, padding: 10 },
  poster: { ...POSTER, borderRadius: 6, overflow: 'hidden' },
  posterImage: { ...POSTER },
  body: { flex: 1, minWidth: 0, gap: 2, justifyContent: 'center' },
  chip: { alignSelf: 'flex-start', borderRadius: 4, paddingHorizontal: 6, paddingVertical: 2 },
  chipText: { fontSize: 10, fontWeight: '700', letterSpacing: 0.5 },
  title: { fontSize: 14, fontWeight: '600' },
  small: { fontSize: 12 },
  strong: { fontWeight: '500' },
  code: { fontWeight: '600' },
  score: { alignItems: 'flex-end', justifyContent: 'center', paddingRight: 4 },
  star: { fontSize: 14, fontWeight: '700', color: '#fbbf24' },
  toggle: { padding: 6, borderRadius: 999 },
  flipped: { transform: [{ rotate: '180deg' }] },
  episodes: { borderTopWidth: 1 },
  episode: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingHorizontal: 14, paddingVertical: 8 },
  episodeTitle: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 8 },
  shrink: { flexShrink: 1, minWidth: 0 },
});
