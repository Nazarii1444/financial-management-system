import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { Camera, Loader2, QrCode, TriangleAlert } from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../ui/dialog';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { Label } from '../ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { useLanguage } from '../../i18n/LanguageContext';
import { fmt } from '../../i18n/translations';
import { useAuth } from '../../context/AuthContext';
import { receiptsApi } from '../../lib/api';
import { errorMessage } from '../../lib/errors';
import { fromDateInput, kindKey, toDateInput, toNumber } from '../../lib/finance';
import { notifyDataChanged } from '../../hooks/useApi';
import { CURRENCIES, type CategoriesList, type ReceiptScanOut } from '../../types/api';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  categories: CategoriesList | undefined;
}

const ACCEPT = 'image/jpeg,image/png,image/webp,image/gif,application/pdf';

/**
 * Receipt → transaction in two steps: upload a photo (the server runs OCR and returns a draft),
 * then review the pre-filled fields and confirm. Cancelling deletes the uploaded receipt.
 */
export function ReceiptDialog({ open, onOpenChange, categories }: Props) {
  const { t, translateCategory } = useLanguage();
  const { refreshUser } = useAuth();
  const fileInput = useRef<HTMLInputElement>(null);

  const [scan, setScan] = useState<ReceiptScanOut | null>(null);
  const [scanning, setScanning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState('');
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState('UAH');
  const [category, setCategory] = useState('');
  const [date, setDate] = useState(toDateInput(new Date()));

  useEffect(() => {
    if (!open) return;
    setScan(null);
    setScanning(false);
  }, [open]);

  const discard = async (current: ReceiptScanOut | null) => {
    // The receipt was uploaded but no transaction made from it — don't keep the file
    if (current && !current.transaction_id) await receiptsApi.remove(current.id_).catch(() => undefined);
  };

  const close = (next: boolean) => {
    if (!next) void discard(scan);
    onOpenChange(next);
  };

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    await discard(scan);
    setScan(null);
    setScanning(true);
    try {
      const result = await receiptsApi.scan(file);
      const d = result.draft;
      setName(d.merchant || d.name);
      setAmount(d.amount != null ? String(toNumber(d.amount)) : '');
      setCurrency(d.currency || 'UAH');
      setCategory(d.category_name);
      setDate(toDateInput(d.date ?? new Date()));
      setScan(result);
    } catch (err) {
      toast.error(errorMessage(err, t));
    } finally {
      setScanning(false);
      if (fileInput.current) fileInput.current.value = '';
    }
  };

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!scan) return;
    if (!category) {
      toast.error(t.transactions.selectCategory);
      return;
    }
    setSaving(true);
    try {
      await receiptsApi.confirm(scan.id_, {
        name: name.trim(),
        amount: Number(amount),
        category_name: category,
        currency,
        date: fromDateInput(date),
      });
      toast.success(t.receipts.created);
      setScan(null);
      onOpenChange(false);
      notifyDataChanged();
      void refreshUser(); // balance changed on the server
    } catch (err) {
      toast.error(errorMessage(err, t));
    } finally {
      setSaving(false);
    }
  };

  const draft = scan?.draft;
  const options = categories ? categories[draft ? kindKey(draft.kind) : 'expense'] : [];

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="sm:max-w-md max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t.receipts.title}</DialogTitle>
          <DialogDescription>{scan ? t.receipts.review : t.receipts.hint}</DialogDescription>
        </DialogHeader>

        <input
          ref={fileInput}
          type="file"
          accept={ACCEPT}
          capture="environment"
          className="hidden"
          data-testid="receipt-file"
          onChange={(e) => void onFile(e.target.files?.[0])}
        />

        {!scan && (
          <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed border-gray-300 p-8 text-center">
            {scanning ? (
              <>
                <Loader2 className="h-8 w-8 animate-spin text-gray-400" />
                <p className="text-sm text-gray-600">{t.receipts.scanning}</p>
              </>
            ) : (
              <>
                <Camera className="h-8 w-8 text-gray-400" />
                <Button type="button" onClick={() => fileInput.current?.click()}>
                  {t.receipts.choose}
                </Button>
                <p className="text-xs text-gray-500">{t.receipts.formats}</p>
              </>
            )}
          </div>
        )}

        {scan && draft && (
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-1 text-xs text-gray-500">
              {draft.amount_source === 'fiscal_qr' && (
                <p className="flex items-center gap-1 text-green-700">
                  <QrCode className="h-3.5 w-3.5" /> {t.receipts.fromQr}
                </p>
              )}
              <p>{fmt(t.receipts.confidence, { level: t.receipts.levels[draft.confidence] })}</p>
              {draft.retake_recommended && (
                <p className="flex items-center gap-1 text-amber-700">
                  <TriangleAlert className="h-3.5 w-3.5" /> {t.receipts.retake}
                </p>
              )}
            </div>
            <div className="space-y-2">
              <Label htmlFor="rc-name">{t.transactions.name}</Label>
              <Input id="rc-name" maxLength={64} value={name} onChange={(e) => setName(e.target.value)} required />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-2 col-span-2">
                <Label htmlFor="rc-amount">{t.transactions.amount}</Label>
                <Input
                  id="rc-amount"
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  required
                />
              </div>
              <div className="space-y-2">
                <Label>{t.transactions.currency}</Label>
                <Select value={currency} onValueChange={setCurrency}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CURRENCIES.map((c) => (
                      <SelectItem key={c} value={c}>
                        {c}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-2">
              <Label>{t.transactions.category}</Label>
              <Select value={category} onValueChange={setCategory}>
                <SelectTrigger>
                  <SelectValue placeholder={t.transactions.selectCategory} />
                </SelectTrigger>
                <SelectContent>
                  {[...options]
                    .sort((a, b) => translateCategory(a).localeCompare(translateCategory(b)))
                    .map((cat) => (
                      <SelectItem key={cat} value={cat}>
                        {translateCategory(cat)}
                      </SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label htmlFor="rc-date">{t.transactions.date}</Label>
              <Input id="rc-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
            </div>
            <div className="flex gap-3 pt-2">
              <Button type="button" variant="outline" className="flex-1" onClick={() => fileInput.current?.click()}>
                {t.receipts.another}
              </Button>
              <Button type="submit" className="flex-1" disabled={saving}>
                {saving ? t.common.saving : t.receipts.create}
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
