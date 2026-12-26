import test from 'node:test';
import assert from 'node:assert/strict';
import {
  applyFilter, autoTitle, canAddRow, chooseSort, clearFilters, fieldSelectionLabel, filterMenuFields,
  hasFilterMenu, hasSortMenu, isInProgressEpisodeRow, isOptionSelected, newRow, savePayload, sortChoices, toggleStatus,
} from '../frontend/settings/homeScreenModel.js';

const copy = {
  any: 'Any', all: 'All', none: 'None', statusCount: '%s Statuses', tagCount: '%s Tags',
  typeCount: '%s Types', mediaTypes: 'Media types', noMedia: 'No media', library: 'Library',
  tags: 'Tags', notTagged: 'Not tagged', notTaggedPrefix: 'Not tagged ', or: ' or ',
};

const statusOptions = [
  { value: 'all', label: 'All' },
  { value: 'In progress', label: 'In Progress' },
  { value: 'Completed', label: 'Completed' },
  { value: 'Planning', label: 'Planning' },
];

const all = { media_type: 'all', available_media_types: ['movie', 'tv', 'music'], sort_choices: { library_query: [{ value: 'title' }] } };

test('the Last Watched preset shows each watched episode', () => {
  const row = newRow(all, 'last_watched', 'a', { lastWatched: 'Last Watched' });
  assert.equal(row.row_type, 'library_query');
  assert.deepEqual([row.sort_by, row.direction], ['end_date', 'desc']);
  assert.deepEqual(row.filters.media_types, ['movie', 'tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'episodes' });
});

test('the Not Yet Rated preset is a completed, unrated, last-watched library row', () => {
  const row = newRow(all, 'not_yet_rated', 'c', { notYetRated: 'Not Yet Rated' });
  assert.equal(row.row_type, 'library_query');
  assert.equal(row.custom_title, 'Not Yet Rated');
  assert.deepEqual([row.sort_by, row.direction], ['end_date', 'desc']);
  assert.deepEqual(row.filters.media_types, ['movie', 'tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'seasons' });
  assert.deepEqual(row.filters.status, ['Completed']);
  assert.equal(row.filters.rating, 'not_rated');
  assert.equal(row.filters.progress, 'all');
  // It saves as the ordinary editable row it is.
  const [saved] = savePayload([row]);
  assert.equal(saved.row_type, 'library_query');
  assert.equal(saved.custom_title, 'Not Yet Rated');
  assert.deepEqual(saved.filters, row.filters);
});

test('the Not Yet Rated preset respects the enabled media types', () => {
  const section = { ...all, available_media_types: ['movie', 'music'] };
  const row = newRow(section, 'not_yet_rated', 'd', { notYetRated: 'Not Yet Rated' });
  assert.deepEqual(row.filters.media_types, ['movie']);
  assert.equal(row.filters.media_subviews, undefined);
});

test('a display level also selects its media type and keeps the menu open', () => {
  const row = { filters: { media_types: ['movie'] } };
  assert.equal(applyFilter(row, 'media_subview:music', 'albums'), false);
  assert.deepEqual(row.filters.media_types, ['movie', 'music']);
  assert.equal(applyFilter(row, 'rating', 'rated'), true);
});

test('choosing the current sort flips it, and All clears the statuses', () => {
  const row = { sort_by: 'title', direction: 'asc', filters: { status: ['Planning'] } };
  chooseSort(row, 'title');
  assert.equal(row.direction, 'desc');
  chooseSort(row, 'score');
  assert.deepEqual([row.sort_by, row.direction], ['score', 'desc']);
  toggleStatus(row, 'all');
  assert.deepEqual(row.filters.status, []);
});

test('the unified filter menu lists Status beside the other fields, once each', () => {
  const section = { media_type: 'movie', filter_fields: [
    { key: 'status', label: 'Status', options: statusOptions },
    { key: 'rating', label: 'Rating', options: [{ value: 'all', label: 'All' }, { value: 'rated', label: 'Rated' }] },
  ] };
  assert.deepEqual(filterMenuFields(section).map(field => field.key), ['status', 'rating']);

  const mixed = { media_type: 'all', filter_fields: [
    { key: 'media_types', label: 'Media types', options: [
      { value: 'tv', label: 'TV Shows', subviews: [{ value: 'shows', label: 'Shows' }] },
      { value: 'movie', label: 'Movies', subviews: [] },
    ] },
    { key: 'status', label: 'Status', options: statusOptions },
  ] };
  // Server order is kept, the media display level is appended, and no field repeats.
  assert.deepEqual(
    filterMenuFields(mixed).map(field => field.key),
    ['media_types', 'status', 'media_subview:tv'],
  );
});

test('Status is a multi-value field in the unified editor and never disturbs other filters', () => {
  const section = { media_type: 'movie', filter_fields: [
    { key: 'status', label: 'Status', options: statusOptions },
  ] };
  const row = { filters: { status: ['In progress'], rating: 'rated' } };
  assert.equal(fieldSelectionLabel(section, row, 'status', copy), 'In Progress');
  assert.equal(isOptionSelected(row, 'status', 'all'), false);
  assert.equal(isOptionSelected(row, 'status', 'In progress'), true);

  // Toggling a status stays in the level and leaves Rating alone.
  assert.equal(applyFilter(row, 'status', 'Completed'), false);
  assert.deepEqual(row.filters.status, ['In progress', 'Completed']);
  assert.equal(row.filters.rating, 'rated');
  assert.equal(fieldSelectionLabel(section, row, 'status', copy), '2 Statuses');
  assert.equal(isOptionSelected(row, 'status', 'Completed'), true);

  // Toggling it off keeps the first status; All clears statuses only.
  applyFilter(row, 'status', 'Completed');
  assert.deepEqual(row.filters.status, ['In progress']);
  applyFilter(row, 'status', 'all');
  assert.deepEqual(row.filters.status, []);
  assert.equal(row.filters.rating, 'rated');
  assert.equal(fieldSelectionLabel(section, row, 'status', copy), 'All');
  assert.equal(isOptionSelected(row, 'status', 'all'), true);
});

test('a single-value choice sends the editor back to the field list, statuses kept', () => {
  const row = { filters: { status: ['In progress', 'Completed'], rating: 'all', progress: 'not_caught_up' } };
  assert.equal(applyFilter(row, 'rating', 'rated'), true);
  assert.equal(row.filters.rating, 'rated');
  assert.deepEqual(row.filters.status, ['In progress', 'Completed']);
  assert.equal(row.filters.progress, 'not_caught_up');
});

test('clearing every filter keeps the media selection and display levels', () => {
  const section = { media_type: 'all', filter_fields: [
    { key: 'status', label: 'Status', options: statusOptions },
    { key: 'media_types', label: 'Media types', options: [{ value: 'tv', label: 'TV Shows' }] },
  ] };
  const row = { filters: {
    status: ['In progress'], rating: 'rated', tag: ['favourite'], tag_mode: 'or',
    media_types: ['tv'], media_subviews: { tv: 'episodes' },
  } };
  clearFilters(section, row);
  assert.deepEqual(row.filters.status, []);
  assert.equal(row.filters.rating, 'all');
  assert.deepEqual(row.filters.tag, []);
  assert.deepEqual(row.filters.media_types, ['tv']);
  assert.deepEqual(row.filters.media_subviews, { tv: 'episodes' });
});

test('only Up Next rows save the caught-up choice', () => {
  const rows = savePayload([
    { media_type: 'tv', row_type: 'up_next', hide_caught_up: true },
    { media_type: 'movie', row_type: 'library_query', hide_caught_up: true },
  ]);
  assert.deepEqual(rows.map(row => row.hide_caught_up), [true, false]);
});

test('the save payload is the flat row list in order, each row with its media type', () => {
  const rows = savePayload([
    { media_type: 'movie', row_type: 'library_query', sort_by: 'title', direction: 'asc' },
    { media_type: 'tv', row_type: 'up_next', sort_by: 'episode_feed', direction: 'asc' },
    { media_type: 'movie', row_type: 'custom_list', custom_list_id: 7, sort_by: 'title', direction: 'asc' },
  ]);
  assert.deepEqual(rows.map(row => row.media_type), ['movie', 'tv', 'movie']);
  assert.equal(rows[2].custom_list_id, 7);
});

test('a new row carries the media type it was created for', () => {
  const row = newRow(all, 'library_query', 'b', {});
  assert.equal(row.media_type, 'all');
});

// Fork rows: shelves, Activity Journal, History and Pinned Up Next.
const forkCopy = {
  ...copy, pinnedUpNext: 'Pinned Up Next', historyRow: 'History', activityJournal: 'Activity Journal',
  shelfResume: 'Resume', shelfStale: 'Stale', shelfUnstarted: 'Unstarted', shelfFinished: 'Finished',
};

test('shelf rows filter and sort like library rows, each with its own status', () => {
  const tv = { media_type: 'tv', rows: [], sort_choices: { library_query: [{ value: 'title' }], shelf_stale: [{ value: 'recent' }] } };
  const statuses = ['shelf_resume', 'shelf_stale', 'shelf_unstarted', 'shelf_finished']
    .map(type => newRow(tv, type, type, forkCopy).filters.status);
  assert.deepEqual(statuses, [['In progress'], ['In progress'], ['Planning'], ['Completed']]);
  const stale = newRow(tv, 'shelf_stale', 'a', forkCopy);
  assert.equal(hasFilterMenu(stale), true);
  assert.equal(hasSortMenu(stale), true);
  assert.deepEqual(sortChoices(tv, stale), [{ value: 'recent' }]);
  assert.deepEqual(sortChoices(tv, newRow(tv, 'shelf_finished', 'b', forkCopy)), [{ value: 'title' }]);
  assert.equal(autoTitle(tv, stale, forkCopy), 'Stale');
});

test('journal, history and pinned rows are recent-only and keep their names', () => {
  const mixed = { ...all, rows: [] };
  const journal = newRow(mixed, 'watch_history', 'a', forkCopy);
  assert.deepEqual(journal.filters, { binge_grouping: true, media_types: ['movie', 'tv', 'music'] });
  assert.equal(hasFilterMenu(journal), true);
  for (const type of ['watch_history', 'history', 'pinned_up_next']) {
    const row = newRow(mixed, type, type, forkCopy);
    assert.deepEqual([row.sort_by, row.direction], ['recent', 'desc']);
    assert.equal(hasSortMenu(row), false);
    assert.deepEqual(sortChoices(mixed, row), []);
  }
  assert.equal(autoTitle(mixed, journal, forkCopy), 'Activity Journal');
  assert.equal(autoTitle(mixed, { row_type: 'history' }, forkCopy), 'History');
  assert.equal(autoTitle(mixed, { row_type: 'pinned_up_next' }, forkCopy), 'Pinned Up Next');
});

test('one journal or history per media type, one pinned row for the whole Home', () => {
  const rows = [{ media_type: 'tv', row_type: 'watch_history' }, { media_type: 'anime', row_type: 'pinned_up_next' }];
  assert.equal(canAddRow(rows, 'tv', 'watch_history'), false);
  assert.equal(canAddRow(rows, 'anime', 'watch_history'), true);
  assert.equal(canAddRow(rows, 'tv', 'history'), true);
  assert.equal(canAddRow(rows, 'tv', 'pinned_up_next'), false);
  assert.equal(canAddRow(rows, 'tv', 'shelf_stale'), true);
});

test('only an In Progress row that can hold episodes offers the episode link', () => {
  const row = filters => ({ row_type: 'library_query', filters });
  assert.equal(isInProgressEpisodeRow({ media_type: 'tv' }, row({ status: ['In progress'] })), true);
  assert.equal(isInProgressEpisodeRow({ media_type: 'tv' }, row({ status: ['In progress', 'Completed'] })), false);
  assert.equal(isInProgressEpisodeRow({ media_type: 'movie' }, row({ status: ['In progress'] })), false);
  assert.equal(isInProgressEpisodeRow({ media_type: 'all' }, row({ status: ['In progress'], media_types: ['movie', 'anime'] })), true);
  assert.equal(isInProgressEpisodeRow({ media_type: 'all' }, row({ status: ['In progress'], media_types: ['movie'] })), false);
  assert.equal(isInProgressEpisodeRow({ media_type: 'tv' }, { row_type: 'shelf_resume', filters: { status: ['In progress'] } }), false);
});

test('saving keeps a disabled row disabled and the episode link choice', () => {
  const saved = savePayload([
    { media_type: 'tv', row_type: 'library_query', enabled: false, open_last_episode: false },
    { media_type: 'tv', row_type: 'library_query' },
  ]);
  assert.deepEqual(saved.map(row => [row.enabled, row.open_last_episode]), [[false, false], [true, true]]);
  assert.equal(newRow({ media_type: 'tv', rows: [] }, 'library_query', 'a', forkCopy).open_last_episode, true);
});
