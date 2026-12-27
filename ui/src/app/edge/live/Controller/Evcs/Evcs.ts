import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { RangeSliderComponent } from "src/app/shared/components/range-slider/range-slider";
import { SharedModule } from "src/app/shared/shared.module";
import { FlatComponent } from "./flat/flat";
import { ModalComponent } from "./modal/modal";
import { PopoverComponent } from "./popover/popover";

@NgModule({
    imports: [CommonModule, SharedModule, RangeSliderComponent],
    declarations: [FlatComponent, ModalComponent, PopoverComponent],
    exports: [FlatComponent],
})
export class Controller_Evcs {}
