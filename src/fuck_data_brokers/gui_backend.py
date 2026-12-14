"""Thread-safe desktop integration with the existing application services."""

from . import formcheck, inbound, pages, person, persona, records, replies, roster, storage, tracker


class OperationCancelled(Exception):
    """A cancellable GUI operation stopped at a safe boundary."""


class Backend:
    def read(self, action):
        with storage.one_at_a_time():
            return action(storage.load())

    def change(self, action, refresh=True):
        with storage.one_at_a_time():
            state = storage.load()
            if refresh:
                roster.keep_current(state)
            result = action(state)
            storage.save(state)
            return result

    def status(self):
        return self.read(tracker.status)

    def broker_rows(self):
        def rows(state):
            skipped = set(state.get('skip', []))
            return [
                {'key': key, **broker, 'skipped': key in skipped}
                for key, broker in sorted(state['brokers'].items(), key=lambda item: item[1]['name'].casefold())
            ]
        return self.read(rows)

    def request_rows(self):
        def rows(state):
            pending = {item['ref'] for item in records.unsent(state)}
            result = []
            for ref, request in state['requests'].items():
                broker = state['brokers'].get(request['broker'], {})
                result.append({
                    'ref': ref,
                    'broker': broker.get('name', request['broker']),
                    'email': broker.get('email', ''),
                    'state': tracker.STATE_WORDS.get(request['state'], request['state']),
                    'sent': request.get('sent_at', 0),
                    'due': request.get('due_at', 0),
                    'pending': ref in pending or records.form_waiting(request),
                    'form': records.form_waiting(request),
                    'mail_labels': [item['label'] for item in state.get('mail', []) if item['ref'] == ref],
                    'log': list(request.get('log', [])),
                    'body': request.get('body', ''),
                    'subject': request.get('subject', ''),
                    'theirs': request.get('their_ref', ''),
                    'request_state': request.get('state', ''),
                })
            return sorted(result, key=lambda row: (row['broker'].casefold(), row['sent'], row['ref']))
        return self.read(rows)

    def import_brokers(self):
        return self.change(roster.load_brokers, refresh=False)

    def add_broker(self, name, email, website=''):
        return self.change(lambda state: roster.add_broker(state, name, email, website))

    def write_letters(self, limit=20, match='', everything=False):
        def work(state):
            made = tracker.prepare(state, limit, match, everything=everything)
            return {'made': made, 'page': pages.write_send_page(state)}
        return self.change(work)

    def write_forms(self, limit=10, match=''):
        def work(state):
            made = tracker.prepare_forms(state, limit, match)
            return {'made': made, 'page': pages.write_forms_page(state)}
        return self.change(work)

    def send(self, limit=20, password=None, progress=None):
        return self.change(lambda state: tracker.send_all(state, limit, password, progress), refresh=False)

    def mark_sent(self, refs):
        return self.change(lambda state: tracker.record_sent(state, refs))

    def inbox(self, password=None):
        def work(state):
            missing = []
            found = inbound.inbox(state, password, missing=missing)
            return {'replies': found, 'missing': missing}
        return self.change(work)

    def reply(self, ref, text):
        return self.change(lambda state: replies.read_reply(state, ref, text))

    def chase(self):
        def work(state):
            result = tracker.chase(state)
            result['send_page'] = pages.write_send_page(state)
            result['forms_page'] = pages.write_forms_page(state)
            return result
        return self.change(work)

    def routine(self, limit=20):
        return self.change(lambda state: tracker.routine(state, limit), refresh=False)

    def save_profile(self, fields):
        def work(state):
            saved = person.set_profile(
                state, fields['name'], fields['email'], fields['city'], fields['region'], fields['country'],
                fields['place'], fields['email2'], fields['reply_only'], fields['alias_domain'])
            rewritten = tracker.redraft(state)
            return {'profile': saved, 'rewritten': rewritten}
        return self.change(work, refresh=False)

    def toggle_skip(self, key, undo=False):
        def work(state):
            broker = state['brokers'].get(key)
            if not broker:
                raise ValueError('That broker is no longer in the saved list. Refresh the broker page.')
            skipped = set(state.get('skip', []))
            if undo:
                skipped.discard(key)
            else:
                skipped.add(key)
                for ref in [ref for ref, request in state['requests'].items()
                            if request['broker'] == key and request['state'] == 'draft' and not request['sent_at']]:
                    del state['requests'][ref]
                records.clear_mail(state, lambda item: item['ref'] in state['requests'] and
                                   state['requests'][item['ref']]['broker'] == key, sent=False)
            state['skip'] = sorted(skipped)
            return {'brokers': [broker['name']], 'skipped_now': not undo}
        return self.change(work)

    def skip_request(self, ref, label=''):
        selected = ref + (':' + label if label else '')
        return self.change(lambda state: roster.skip_brokers(state, selected, False))

    def business(self, enabled):
        return self.change(lambda state: roster.business(state, enabled))

    def check_form(self, ref, url=''):
        return self.change(lambda state: formcheck.form_check(state, ref, url))

    def form_demands_id(self, ref):
        return self.change(lambda state: tracker.form_demands_id(state, ref))

    def set_broker_reference(self, ref, number):
        return self.change(lambda state: tracker.set_their_ref(state, ref, number))

    def teach(self, kind, phrase):
        return self.change(lambda state: replies.teach(state, kind, phrase))

    def apps(self, text=''):
        return self.read(lambda state: roster.apps(state, text))

    def more(self):
        return self.read(person.more)

    def learned(self):
        return self.read(replies.share)

    def personas(self):
        return persona.everyone()

    def persona_history(self):
        return self.read(persona.history)

    def run_persona(self, name, minutes, show, say, cancel_requested):
        with storage.one_at_a_time():
            state = storage.load()
            runs = (state.get('persona') or {}).get('runs', [])
        who = persona.get(name or (runs[-1]['persona'] if runs else ''))

        def progress(message):
            say(message)
            if cancel_requested() and not message.startswith('\nStopped early'):
                raise KeyboardInterrupt

        done = persona.session(who, minutes, show, say=progress)
        with storage.one_at_a_time():
            state = storage.load()
            persona.record(state, done)
            storage.save(state)
        return done
